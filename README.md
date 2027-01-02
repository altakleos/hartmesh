# 🦌 DeerFlow - 2.0

English | [中文](./README_zh.md) | [日本語](./README_ja.md) | [Français](./README_fr.md) | [Русский](./README_ru.md) | [Português](./README_pt.md) | [한국어](./README_ko.md)

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](./backend/pyproject.toml)
[![Node.js](https://img.shields.io/badge/Node.js-22%2B-339933?logo=node.js&logoColor=white)](./Makefile)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

<a href="https://trendshift.io/repositories/14699" target="_blank"><img src="https://trendshift.io/api/badge/repositories/14699" alt="bytedance%2Fdeer-flow | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>
> On February 28th, 2026, DeerFlow claimed the 🏆 #1 spot on GitHub Trending following the launch of version 2. Thanks a million to our incredible community — you made this happen! 💪🔥

DeerFlow (**D**eep **E**xploration and **E**fficient **R**esearch **Flow**) is an open-source **super agent harness** that orchestrates **sub-agents**, **memory**, and **sandboxes** to do almost anything — powered by **extensible skills**.

https://github.com/user-attachments/assets/a8bcadc4-e040-4cf2-8fda-dd768b999c18

> [!NOTE]
> **DeerFlow 2.0 is a ground-up rewrite.** It shares no code with v1. If you're looking for the original Deep Research framework, it's maintained on the [`1.x` branch](https://github.com/bytedance/deer-flow/tree/main-1.x) — contributions there are still welcome. Active development has moved to 2.0.

## Official Website

Learn more and see **real demos** on our [**official website**](https://deerflow.tech).

## HartMesh application

Closed-registration installations can find colleagues by the beginning of a
name or email address. Deployments with open registration continue to require
the whole email address.

Open the conversation menu from the title or More to find files, download
the transcript, rename, pin, share, or delete a conversation. Optional tools
appear there when available. On wide screens, Files also opens the file panel
directly.

The message box offers Attach, answer settings and Send in one row. An
unsent message stays in the box with its next step. When a reply is underway,
supported sessions can send another message after it or use text in the
current reply.

New chat lets you start typing as soon as the page appears. The conversation
menu loads once the chat starts. Before your first finished reply, New chat
also offers shortcuts to attach a file, speak where the browser supports voice
input, or focus the message box. On short screens, scroll the shortcuts or a
long draft above the message box controls. Starter cards and Send stay in place
when a scheduled-task notice appears or is dismissed. The file picker uses the
current language without loading a second dictionary when you open New chat.

Settings opens on a list of sections with their current values. On a phone,
Back returns from an open section to that list. On a wider screen the list and
section stay side by side. You can reload a link to an open Settings section.

Administrators can switch models on or off and choose the default in
**Settings → AI models**. If the new default uses a company key first,
Settings asks for confirmation and names the company that receives the conversations.
When administrators can supply company keys, open **Your company's own keys**
to review them or add one. Check the destination and costs, then select models.
Only models that answer a test message are added.
Select a saved key to change its models, check for additions or give it
priority over the included service. Replacing it can reduce the selection.
Review any losses before confirming. Removing it here leaves it active
in the account that issued it.

Settings → Connections separates your connected services, services you can add,
and company connections. Open a service to connect, check, reconnect or
disconnect it. Administrators open service switches and company connections
from the same section. Installation operators can supply the
[service catalogue](deploy/compose/README.md#connections-by-sign-in) from disk.
Services use the pictures, setup instructions and help supplied by the installation’s service catalogue.
Providers can add [operation descriptions](backend/docs/TOOL_DESCRIPTIONS.md) and compare them with the tools a service offers during verification.
Pack checks also recognize [conditional edit mappings](backend/docs/item-versions.md). These mappings apply only to controlled, offline calls.
Providers can also [review service instructions](backend/docs/REVIEW_COMMAND.md) on their own test installation and prepare a separate pack candidate.
If a service administrator blocks an action, a card appears beside that step. A note below the reply lists anything the service withheld. See [what a service leaves out and blocks](deploy/compose/README.md#what-a-service-leaves-out-and-blocks).
If a connected service needs your approval to do something you asked for, answer its question in your chat. Other readers cannot see the question or your choices. Telegram directs you to the web chat and includes a link when the server has a public URL.

Scheduled tasks cannot grant approval. If a service requires it, the attempt fails, even if a goal check reports success. The task history and its conversation explain which service needed permission.
If the chat cannot load the question, **Try again** checks its status without submitting an answer.

The operator can install a common product name, browser icon and logos for light and dark backgrounds. See [installation identities](docs/RUNTIME_PRODUCT_IDENTITY.md).

On HTTPS, you can [install HartMesh from your browser](docs/WEB_APP.md) or keep using the site in a tab. Both need a connection and the usual sign-in.

Operators can [review team permissions](deploy/compose/README.md#team-permissions)
with `python -m app.team_policy`. Changes to the installation's team records
use the rules in its database. Installing new pack files alone leaves those
rules intact. Formats 2 and 3 separate answering for a team from accepting work.
Format 1 grants neither. Format 3 also lets providers review separate permissions
to change and remove ordinary team notes. Live team notes remain unavailable.
Team roles give no access to chats, files or tools.

Appearance keeps the light or dark choice and language in this browser. When the installation offers themes, everyone starts with its default. Choose a different theme in Settings → Appearance to use it on every device. Without themes the app keeps its usual look.
In chats, the theme’s background continues below the message box to the bottom of the window.
Operators can [check optional installation themes](deploy/compose/README.md) before an upgrade. Signed-in browsers can read the catalogue at `/api/v1/themes`.

Each workspace page has one main landmark. The workspace navigation landmark
includes New chat, recent chats and the account menu.

The workspace starts in light mode. Settings → Appearance lets you choose light,
dark, or the device setting, and set the browser language. The language and
theme category use full-height native menus. Account shows how you sign in and
opens your data download. Notifications reflects this browser’s
permission. About shows a copyable version and includes provider support for
administrators.

While the [technical screens](deploy/compose/README.md#technical-screens) are on,
About tells administrators so. They see token counts under answers and on
subtasks, and can turn them off for themselves under Appearance, in this browser.
The address of a Settings page that a person isn't offered says so.

This distribution builds its authenticated workspace from `frontend-hm/`.
The sibling `frontend/` is the pinned upstream reference. HartMesh's routes and
selected UI features are listed in the [frontend scope guide](docs/FRONTEND_ISOLATION.md#product-scope);
the upstream website's landing pages and showcases are separate from this UI.

In web chats, an accepted message stays near the top while the answer grows below it.
Scroll, touch the conversation, or press a scrolling key to take control. Use the
jump-to-bottom button to follow the latest answer. Messages taller than the
conversation keep the usual scrolling behavior.

Invalid cron fields remain custom expressions instead
of appearing as a valid preset. Optional extension packages can publish bounded
usage documentation through the authenticated plugin API.

Conversation IDs are case-sensitive. An ordinary chat keeps its original ID in
file links even when the host filesystem folds case. Before upgrading a deployment
with mixed-case IDs, stop its writers, back up its storage and check the existing
directories using the [thread storage upgrade guide](backend/docs/THREAD_STORAGE_UPGRADE.md).

File clients can check `file_browser` in `GET /api/features` for supported operations.
Each source lists its operations. The versioned API returns a selection’s current
metadata and revision. For inspectable agent homes it also lists bounded folders
and opens regular files. Managed Shared can remove the selected file after checking
its revision, publication and your current access. Undo uses the receipt from a
new copy. A duplicate returns the existing file. If an operation is missing,
keep it unavailable.

From a synth’s page, **Share** adds colleagues to that synth. Remove access
from **Shared with** in its Settings. When several synths are selected on
the list, sharing can add and remove people together.

In a shared synth conversation, open **People in this conversation** to add a
colleague who can use the synth. Owners can share the synth from the same
flow, then come back and add the colleague. Confirming the add gives them
access to the whole conversation and its files. Owners can also resume a
paused synth above its message box.

If a synth’s reply stops, the web chat and Telegram tell you what to do next.
When a command may already have taken effect, check the saved files or the
service it used before trying again.

An ordinary conversation’s owner can choose **Share conversation with everyone**
to review the current messages and presented files before publishing a frozen
copy. Find it in **Files → Company shared → Conversations**.
**Continue** opens a private chat with the assistant. The first message can
include the files copied into that chat. Removing the snapshot leaves existing
private conversations and their copies intact. The published copy retains the
messages and files you reviewed if the original chat changes.

Hartmesh clears private workspace caches when the signed-in account changes.
Artifact, My Files and Shared reads, copies and hashes refuse symlinks throughout the
source path; these operations require descriptor-relative no-follow filesystem
APIs (Linux/macOS); HTTP reads return 501 on unsupported hosts, including native
Windows. Workspace capture raises a capability error there and cannot certify
output completeness. Interrupted provider-key
updates settle their database and active configuration changes before accepting
another edit; refresh settings to see whether the interrupted update completed.
Files saved to My Files or Shared become available only after the copy finishes;
new copies never overwrite existing files. On managed storage, Shared records
the staged file’s identity and each proposed name before making the file visible.
After an interruption, the Gateway can finish recording the copy or confirm that
it never landed. Older interruptions can still require operator inspection.

Shared Remove and Undo carry the publication ID they displayed, so a stale action
cannot remove a newer publication at the same path. Removals hold private staging
until the publication record settles. On managed storage, other Shared files can
still be listed and opened while an interrupted removal awaits recovery. The
host restores or finishes the removal from its journal and publication record.
For a legacy Shared directory, preserve its private `.shared-state` folder
together with Shared storage and the publication database when backing up or restoring.

[Synths](docs/AGENT_EXECUTION.md) have their own persistent storage and instructions.
Each synth sandbox accepts two concurrent runs by default. The provider can change
`sandbox.max_runs_per_synth_sandbox` and restart the Gateway, or set
`SANDBOX_MAX_RUNS_PER_SYNTH_SANDBOX` in the [Compose installation](deploy/compose/README.md#memory-budget)
and recreate the Gateway. Each sandbox still uses one slot with the same CPU and memory limits.
English sentences capitalize unnamed providers and colleagues while preserving the spelling of real names.
The pause notice in Settings clears when the synth resumes.
Chat and Telegram show when a synth is starting its sandbox, even partway
through a reply. After 30 seconds the message explains the longer wait.
When a synth needs its public skills, the Gateway copies them in batches
and checks the installed bytes before use. The bundled slim sandbox loads
the interactive terminal and notebook client when first used. A first
terminal or notebook request can therefore take longer.

An operator can [stop active replies](docs/STORAGE_SPACES.md) even when a synth has no open sandbox.
In synth Settings, heavier labels distinguish rows from their values.
A synth card opens the synth from anywhere on the card. Open **Share several**
under **Mine** to add or remove people on several shared synths at once.
Open **New synth** from the Synths list and describe what it should do, pick a job
from the list, or write its instructions yourself. If the assistant needs more
detail, focus returns to your description with the question. If writing fails,
focus moves to **Try again** when a retry is available.
Then choose its name and who
can use it. The form keeps what you entered if creation fails and opens the
first conversation when it succeeds. That conversation says what the synth needs,
such as a file or a service. The owner of a private synth can make a shared copy
of it: a new synth with the instructions, and nothing of what the private one knows.
Where a service offers it, choose what a synth may do with that service. The first finished reply in an ordinary
chat can also offer to create a synth. Either answer is saved with the person's
preferences.
A synth's page opens on its conversations. Its name and sharing details stay above
the tabs. Open a conversation from anywhere on its card. An owner can resume a
paused synth from the notice above the tabs.
Open **Settings** to see the current values and choose a section. On narrow
screens a section opens on its own page. On wider screens it opens beside the
rows. Owners can edit the instructions, manage sharing, and pause, hand over or delete
the synth from this tab. Colleagues can read the instructions and see who has access.
A private synth is for its owner. The owner of a shared synth can give colleagues
access. A shared synth can keep working for those colleagues while it has no owner. The opt-in management
API supports inspection, generation-checked rename and instance conversations.
Those conversations use the adopted definition and one qualified Docker Home
across chats, for its owner and the people it is shared with. The line below the
message box explains who can read the conversation and what the synth remembers.
The model's thinking in a synth's conversation is shown to nobody, its owner
included; the conversation still shows that the synth is working.
These conversations inherit no requester files, private skills, memory or credentials. When the operator enables company
connections, the owner of a synth can switch a selected company HTTP or SSE
connection on for it. Everyone with access sees its name. People can
also enable their own service connections individually in the synth's Settings.
Only a reply to that person's message can use the personal connections they enabled.
Synths can still propose and report work in Telegram with no company connections.
Each synth has its own DeerMem facts. The Gateway checks who can see the
conversation and rejects stale writes. The owner manages the shared facts.
In middleware mode the synth can also use facts you share only with it,
in a conversation that has always been yours alone. Those facts stay off
the owner's shared memory page. A reply may still mention them, so check
the conversation before sharing it.
The synth's Files tab and direct Home file APIs accept uploads up to 64 MiB
before or during a run, reuse identical files and preserve different files under
numbered names. Authorized people can edit a loaded revision, create folders,
rename and remove files without starting a sandbox. Writes retain human
attribution and recheck current access.
After an operator closes a sandbox, the Gateway verifies cleanup before
starting a replacement when needed. If cleanup is uncertain, the sandbox stays unavailable.
See [the file API](docs/AGENT_EXECUTION.md#direct-agent-file-writes). Open **Synths**
for Conversations, Files and Tasks. The owner also has Settings for its instructions,
people, connections, memory and Telegram. In a synth's **Files** tab, choose **Library** or **My conversations**.
Open a file to read it, download it or choose **More** for copies and other actions.
Owners can use **Add** to upload files or create a folder, and **More → Edit** to
edit library text. If another change arrives first, save your draft as a separate
copy or discard it. Attachments save to their conversation’s folder. **From a conversation** in
the attach menu copies a file presented in another chat. In a personal chat,
you can also browse the agent conversations you are in. The composer shows the source
conversation beside the attachment. If you sign in to a service from a chat, your
message and its files are still there when you come back within 15 minutes; after
that the chat asks you to attach them again. You can also paste a conversation link
into the composer and ask about that conversation on your next turn. In an
ordinary personal chat, ask the assistant to bring over a file from a linked
answer. A confirmation shows the copied filename, and the copy stays in the
receiving chat's uploads. Giving a file
to a synth asks for confirmation. The copy stays in the receiving conversation’s
folder. Only its participants can open it. Save to library makes a copy available
to everyone with access to the synth. If the library is unavailable, the save
button reports which file could not be saved. If the owner enables a company
connection, the synth can send files it reads to that service. The owner can update the
instructions and sharing, pause, resume or delete the synth.
Messages that supply a valid time zone give the model the person's current local
date and UTC offset without adding that context to the saved conversation.
Synth conversations can offer a web-page link when
a task belongs in the web app; the receiving client resolves it with current access.
Work shows starting, running, stopped and interrupted attempts, with explicit
Resume. Attention routes questions to eligible people by name; a reply starts no run.
If a synth’s idle sandbox loses its network proxy, the Gateway can close its
remaining resources after verifying their identities, including during startup.
A later step can start a new sandbox with the synth’s existing files.

Qualified sandboxes support the provider's restricted network and read-only
Shared binding alongside Home, without publishing a sandbox or relay port.
The Compose bundle enables managed storage and agent creation by default: ten
account seats and ten places for agents, at most five of them owned by one person.
It prepares 21 GiB plus disk headroom; these are allowances, not created agents.
Read the [upgrade preflight](deploy/compose/README.md#upgrading-to-synths) before upgrading.
Required CI now checks 27 shipped-bundle storage and agent journeys,
including Work outcomes, concurrent ordinary chat, idle sandbox reuse and
interrupted-attempt containment. Native CI uses real resident admission and
proves original-container removal before replacement. See the
[qualification limits](docs/AI_EMPLOYEE_QUALIFICATION.md).
The Gateway tracks capacity across ordinary chat and synth sandboxes.
It counts uncertain starts and completes cleanup before releasing capacity. See the
[registry foundation](backend/docs/RESIDENT_REGISTRY.md).
Its restart foundation counts each uncertain durable attachment separately and
requires a complete validated snapshot before opening admission.
The staged runtime also provides a private host-controlled admission guard.
It blocks new acquisition and client publication while allowing existing lease
cleanup and qualified storage inspection. Managed Gateway startup installs the
coordinated runtime and opens execution only after successful qualification.
Private restart-accounting seams retain qualified sandbox primaries in the
existing capacity pool without creating clients. A bounded read-only inventory
includes stopped containers and historical prefixes; missing or ambiguous facts
prevent it from reporting complete accounting.
The staged startup coordinator retains work across timeouts and retries, checks
complete accounting before opening admission, and drains shutdown in order.
After a Gateway restart, idle sandbox checks leave recovered chat sandboxes
available for startup accounting once their previous ownership leases and
recovery grace periods expire.
The run API distinguishes a Gateway shutdown from a human Stop. Shutdown records
its reason before cancelling active runs. A run that finishes during shutdown
keeps its outcome. If shutdown interrupts unfinished checks in a conversation
job, the Gateway can start one replacement run. A Stop that wins the race
with shutdown or an interrupted model stream prevents that retry.

Synths and their helpers use the tools authorized for each
run. Installed or configured middleware keeps its hooks. Its tool declarations
apply to ordinary personal conversations. On deployments that use delta
checkpoints, a middleware that restores tool declarations when copied can
prevent an instance run from starting. Updating its copy behavior restores
the run. Existing conversations remain readable.

When you reopen a conversation, only finished replies show a completion time.
A partial reply remains in the conversation after you stop it.

A synth’s runtime guidance describes its working folder, library and
available file tools. Files survive conversations; clearing recalled memory does
not remove them. Presenting an output registers a mutable reference: viewing and
downloading it still require current access to the conversation or file area.
A registered reference does not certify a completed download or immutable bytes.
A conversation with a synth is read only by the people in it. Anyone in it can add a
colleague who has access, who then reads all of it, and can take it off their own list;
the last person's removal deletes it. Each message records who sent it, and only that
person edits it or has it answered again. It is not read into another conversation.
`/workspace/synths` lists synths and offers creation. Pausing keeps files, sharing
and readable conversations while the host stops the sandbox. Uncertain outcomes
remain pending. Resuming rechecks current rights. New synths start with their own
empty files and memory. A conversation disables Send when the synth's storage is
full and checks for room again. Files from before the upgrade include dotfiles.

[Tasks](docs/AGENT_WORK.md) let everyone with access to a synth give it
objectives with success criteria, see them all, and start work on them; every synth
takes them, with no switch. **Work on this** and **Resume** explicitly
start an attempt, in the task's own conversation, which everyone with access
reads; saving a task or response never starts a run. The owner edits,
decides, accepts and answers the synth's questions. A task names files of the
synth's library, of its tasks or of the designated Company shared folder. Files of a conversation
are copied to it when it is given from there.

Open **Tasks** to see work waiting for a person, open tasks and
finished ones. Even an old task stays in view while it is unfinished.
**Done** shows the five most recently finished tasks. Use **Show older**
to see more. Choose **New task**, describe the work and how to check
the result, then choose **Save task**. **Add a file** lets you pick a file
from the synth's library. To change a task, open its page and choose
**Edit…**, then **Save changes**. If the synth's instructions have changed, the owner
can check whether the task still fits. The confirmation shows the local
date of the change when the service recorded it.

On the task page, owners can answer questions with a choice, text or a
file from the synth, record a decision, and review a report. Clear an optional
choice to send a different answer. While a save waits for uploads you can remove
a file to leave it out. An answer can include up to 16 files. **Save only** leaves
the work waiting. **Save and resume** starts a separate run after the answer is
confirmed. Decisions and requests for changes offer the same choice when work
can start. Everyone with access can read saved answers. The task names
who answered or decided even after an ownership change. Once work resumes, the
list shows the running attempt and its start time. Only unsent answer text
is kept in the current browser tab, separately for each account and task.
New task text also survives browser Back in the same tab for that account
and synth. Saving or explicitly discarding it clears the draft. A progress update
during an edit may require a second save. The task version stays pinned
so a concurrent rewrite cannot be overwritten.
If a refresh fails, the page keeps your work and offers **Try again**. You can
keep typing. If the synth replaces a question, review it before saving your draft.

A reviewer’s request-for-changes note stays in later attempts’ context until the
result is accepted or the task is cancelled or reopened.
In an agent bot, Start on a task awaiting review opens the current full
review, including permitted result files, even with proactive notifications off.
Review controls become available after the complete reply arrives; accepting a
result still requires confirmation.
An unadmitted Start in an agent bot shows the agent's current paused
status, with the existing access-loss notice taking precedence.
Change and Withdraw explain lost permissions when pressed. A denied Stop keeps
the original attempt and identifies its requester only with current access.
If permissions change after a preview, Start and Save explain missing access
without showing task contents. Restored access requires another press.
Saved Starts report current lifecycle and execution-readiness refusals. When
access and execution are restored, a fresh preview requires a new Start press.
Unattempted saved tasks explain current lifecycle and permission loss
while preserving their original Save or Save and Start operation.
Saved Change, Withdraw and Stop refusals explain current permission loss without
reissuing the command. Typed Stop replies remain tied to every selected attempt.
Restoring Stop access offers a full preview and requires a new press.
A Retry on an unknown operation explains current permission loss while preserving
that operation and its original execution. Known committed results remain visible.
A requester can retry their own unfinished physical Stop without being the owner;
the original target and run-cancellation permission still apply.
Retry also reports a paused agent and lost access. A known
receipt is recovered while paused only when current access still permits it.
Current access controls Work visibility. In Work and Attention, select a
referenced filename to open that file if you still have read access to its Space.
Uncertain execution requires qualified containment and explicit recovery.
The Work command API can stop one exact running attempt without cancelling the
task. It requires the run cancellation capability, and the owner or
that attempt's requester with current access. Delayed cancellation stays tied
to the original attempt; its acknowledgment keeps Stop pending until that attempt
settles. Work attempts run autonomously:
questions go through `report_work` to the owner, and blocked sandbox
connections are denied and marked on the tool result while the attempt continues.
Bounded details added by tool middleware remain in saved conversation results;
the terminal output inventory confirms the enriched artifact when it is retained.
Interactive synth conversations offer the owner temporary site approval.
In ordinary web chats, you can deny the request, allow the site for the time
shown or choose **Allow until this sandbox closes**. This chat runs code in
a sandbox. It can stay open across replies or close while the chat continues.
Each synth website request belongs to its original sandbox. Denying a request
leaves other permissions in place. Regenerating a reply never renews access.
In the web conversation, an expired website request closes without recording
a new answer. If the sandbox is busy, the request stays open for you to answer
later. A saved choice records what someone selected. Access may have changed.
If an interrupted approval did not take effect, ask the synth to try the step
again and choose Allow on the new request.
Synths read blocked-site events through their prepared
sandbox provider, so manager prompts and denied-result details reach the same
conversation path without reading another sandbox's events.
[Attention](docs/HUMAN_INPUT_REQUESTS.md) gives a synth's owner its
questions, decisions and results to review. Open a row to answer on the task
without losing your place. **Answered** shows replies awaiting pickup. **All**
includes closed questions and those from shared synths. Saving alone starts no run. Domain rules remain in skills and optional trusted plugins.

When answering a question, choose **Add a file** to pick an existing file or
upload one from your phone or computer. Uploads go into the synth’s files,
where everyone with access can open them. Removing an attachment from your
answer leaves the uploaded file there.

The [Storage Spaces foundation](docs/STORAGE_SPACES.md) adds stable resource
identity, personal/company custody and explicit typed grants. Company custody
does not make data public. With a qualified provider volume inventory and a
persistent database, `/workspace/spaces` offers ordinary folders, dotfiles,
uploads/downloads, text editing and explicit cross-space copies independently
of chat. Default My Files and Projects plugins look up the assigned user Space;
Shared looks up the company Space. Feature requests never allocate storage. The
staged Compose build returns a structured 503 when that assignment is missing;
startup creates the native Company Space after host qualification. Shared publishes
through host workflows with members holding READ/EXPORT only; direct edits and
writable attachments remain denied. Creating a new account assigns its personal
Space and company READ/EXPORT grant after the account commits. Typed Compose
plans enforce user seats across local and SSO creation; the operator can release
a disabled account's seat. Startup and each 60-second pass repair missing personal
assignments and company grants, oldest account first. Released-volume cleanup
arrives in a later integration change. Qualified ordinary chats use the assigned User Space
for conversation files and My Files, with Shared mounted read-only. Legacy folders
are not adopted or moved. Shared access requires explicit resource grants; company
custody does not grant access. Disable a convenience feature without deleting its
resource; its generic folder remains available under current grants.
The [consumer handoff](docs/STORAGE_SPACES_CONSUMER.md) covers asynchronous callers,
trusted nonhuman identity, wiki/repository/SQLite qualification and supported
single-host native attachments.
The [backing requirements](docs/STORAGE_SPACES.md#qualified-linux-backing) describe
the fixed filesystem byte/inode bounds and platform reserve. Administrators can
create quiesced backups, restore with current grants, archive and delete through
the generic recovery controls. Storage preparation and quiescence tolerate
processes exiting during inspection. The operator still refuses when a visible
process has unreadable mount facts. A trusted consumer can attach native roots
on the qualified local Linux Docker host; lifecycle changes require confirmed containment.
Closures record who began them and why. Trusted host code can contain a sandbox
without advancing its Space generation; confirmed closures notify consumers after
commit. Uncertain creation or Docker replies keep the attachment pending.
Multiple native attachments and Gateway file writes can share a Space. File
publication preserves revision and collision checks; applications coordinate
their own concurrent writes. Backups, restores and deletion still require every
attachment to be fenced. Pending file writes block further mutations while
ordinary reads remain available; pending lifecycle operations block all access.
Host recovery proves interrupted file effects or reconciles exact feature receipts
when attachments are fenced and storage verifies. Live writes hold private locks;
unprovable outcomes stay pending. Busy responses include their workflow or
lifecycle cause.
Qualified bound roots also verify a private marker against their durable backing
identity before file or attachment use. Missing or conflicting markers make the
Space unavailable. Startup can add an absent marker to an existing verified
binding without changing data; ordinary requests and readiness retries cannot.
Concurrent resource allocation rechecks ownership before publishing private state;
requests that find an existing feature resource use its current access grants.
Typed Compose pools give the Gateway group write access to each mounted parent
so the host can renew retired roots safely. Containers receive data roots or
admitted descendants. Startup repairs only the parent permissions after proving
the exact image, filesystem identity and writable mount; it creates no missing
data or control roots.
Installed extensions can negotiate storage contract v1 with plugin contract v4.
Actions, model tools and services use host-bound resource capabilities and typed
actors; nonhuman callers never impersonate a human owner. Resource pages request
`?space=<stable-id>` and the host checks current grants before mounting or invoking
actions. Older page/action contracts remain supported. See the
[extension storage contract](docs/STORAGE_SPACES.md#extension-storage-contract).

In an ordinary conversation, Tab to a returned file's name and press Enter or
Space to open its preview. On wide screens, keyboard focus moves to the preview's
Close button. Closing the preview returns focus to the file. Canceling the
conversation's delete question returns focus to the menu opener. Deleting the
open conversation moves focus to the New chat message box.

Editable artifact previews capture at most 2 MiB so their SHA-256 and byte ranges
describe the same bytes. Larger artifacts stream from one opened file without a
full-content hash. Workspace change scans also retain directory and file descriptors;
unreadable or changing files make verification incomplete rather than complete.

Select text in a supported preview to quote it in a side chat. For an editable
file, load the full source to request a rewrite of the selected passage.
Review the replacement, apply it to the draft, then save against the original
revision. See [Quote and rewrite a passage](docs/guide/file-previews.md#quote-and-rewrite-a-passage).

Skills can publish `*.view.json` results with facts, text, lists, tables,
raster images and attributed notices. A returned view appears as one report
card. Open it to read the report and download, save or share its available
files from the footer. Recorded presentations and authenticated reads
determine which files can be used. A view that cannot be displayed remains
downloadable under working files, and its other outputs remain available.
See the [passive view contract](contracts/artifact_view/README.md).

The [standalone skill examples](examples/skills/README.md) produce supplier
comparisons and procedure summaries through that same contract. Install their
archives with delegated private-skill management. Source JSON and successful
PDF, spreadsheet or Word exports remain ordinary files; unsupported PDF text
or a failed format produces an explicit notice while preserving the other outputs.

A view can identify a distinct ordinary sibling as its `primary_source`.
When both files are already presented, opening that source prefers its unique
valid result view while retaining canonical source controls. Association reads
only named sibling views, with eight candidates and two readers; malformed,
incomplete or ambiguous sets preserve ordinary rendering. Passive and native
presentations share explicit selected-file controls and authenticated availability
checks; source files and images are included only when explicitly exported.

Trusted deployment plugins can also present specialized artifacts through the
existing plugin installation and restart lifecycle. Installed handlers can
return a passive view or mount their own DOM; producer files cannot register
code. Plugin pages and conversation actions appear only for installed, enabled
contributions. Preview failure preserves bounded source access, while editing
and downloading use the canonical file. See the
[artifact plugin contract](contracts/artifact_view/plugins.md).
The root example and production Compose template explicitly enable the installed
historical-report compatibility package. Existing custom configurations need the
same `plugins:` entry and a restart to retain historical cards.
The report skill now publishes a passive view with explicitly generated downloads
inside each immutable draft. Its existing Python formatters own the displayed
values and checks. Oversized views explain omissions; failed views retain ordinary
formats. The report model schema ships with the skill.

In a conversation with a numbered report, the newest draft has the report card.
Open earlier drafts from their rows or the conversation's Files list. Each draft
keeps its own downloads and sharing actions. A report that was withheld shows
what was checked. Published files still show their sharing status when you
reopen the conversation.

The business-report skill includes compact charts and check summaries for a
phone. Its short web reply leaves the figures in the report, while chat
channels keep the figures in the message. Later drafts keep separate PDF, Word
and Excel filenames. A failed totals check returns a view of the checks and
what to do next.

Shared controls and the chat composer provide 44 px press targets on narrow or
touch screens and at least 36 px on other screens. Checkboxes and radio
buttons show an outline during keyboard navigation. The chat composer offers
answer settings for models that support thinking. For other models, **Options**
still lets you improve the wording of your message and switch models when more
than one is available. If another model takes over a reply, chat identifies
both models above the response. The same detail appears in shared copies
and downloads.

If no model responds, **Send again** below the latest warning submits a
fresh copy with the model currently selected. It keeps the existing chat
intact and leaves any draft in the composer. The copy reuses the original
attachments and knowledge selection.

When the workspace cannot check your session, **Log out** in the outage notice
clears this browser's session and opens sign-in.

In **Files**, open **My files**, **Company shared**, or **Synths** from the
tabs. A file row opens its preview in the workspace. The preview appears beside
the list on wider screens. Use **Download** at the foot to save the file or
**More** for the actions you can take. Browser Back returns to the selected row
and folder. The current folder and file are part of the address. Text, Markdown,
PDFs, pictures, sound and video can be previewed from the file's page.
For long text, choose **Load full file** before copying all the text.
If a refresh fails, the open file stays available while you retry the list.
Screen readers can jump to **Files**, the current folder, or the open file
using the page's main heading.

In a synth's Files tab, use **Locations** to reach the other places you can
open. Searches in that tab filter the current folder.

The file browser API accepts the observed revision when deleting a personal
file. A stale revision leaves the file available. Any Company shared copy also
stays available after a successful deletion.
On supported Gateways, opening either location loads the current
folder, including groups that contain a visible file. Entering a search loads the available files across that location. Folder
listings and search results each indicate when they reach their own limit.
The folder limit applies in name order. Newest and Largest sort the listed rows.

When storage is full, saving, sharing or uploading a file explains how to
make room or get help. Choose **Attach → From My files** to copy a file into a chat.
In a synth conversation, check who can open the copy before confirming. Later edits to the original leave the attachment intact.

To add a chat file to My files, choose **Save to My files**. In the developer workspace with
managed Storage Spaces, choose **Spaces → your personal Space → files**, then
**Upload file** or **New folder**. The Files
browser shows the folder once it contains a visible file. In an agent’s Files
tab, **Upload** and **New folder** use the current writable Home folder.
Use **Share with everyone** to publish a company-visible copy. Sharing a
changed file from the same path in My files replaces the copies you previously
published from there. If publishing fails, the earlier copies stay available.
My files shows which files are shared and whether the shared copy is an earlier
version. Open the file to visit its copy in Company shared, share this version
instead, or stop sharing. Stopping leaves your own file in My files.
Open **More** and choose **Delete…** to delete the version you opened. If
the file changed, open it again before deciding. A copy in Company shared
stays available until it is removed there.
Company shared shows who shared each file. Open **Shared conversations** at
the top to see full titles and who shared each copy. Searches in Company shared
also match the conversation titles already loaded.
Shared files and conversations keep the publisher's identity after an account
is released, while the replacement address stays hidden.
Older Gateways supply their existing file lists to the browser. Eligible new
publications offer **Undo** when the Gateway can verify that exact copy.
Sharing an updated conversation replaces your earlier copy once the new one
is ready. If report download availability cannot be
checked, the card offers **Retry check**; it checks the files again without
regenerating them.
Operators can set an administrator support link with the tenant bundle's
optional `provider.json`. Customer
branding and provider support remain separate; see the
[tenant bundle configuration](deploy/compose/README.md#tenant-bundle).

Redis-backed login lockouts count concurrent failures atomically across workers;
an expired-lock check cannot overwrite a newer failure or administrator unlock.
Redis failure or sustained write contention refuses login until the store is
available. Sandbox prewarming skips busy requests without queuing speculative creates. It also requires the caller's `sandbox:execute`
permission, in addition to permission to write the conversation.

**Settings → AI models** lists, for each model, the companies that receive what
people write and, where prices are known, what it costs compared with the default.
Choose a model's name for details. If switching a model on means that one more
company receives chats, the page asks first. The facts come from the product pack; what it doesn't say is
shown as not known. Administrators also manage model credentials there, under
**Your company's own keys**. In **Web search**, choose a service for the
installation. A successful check of a new search key saves it and selects
that service. Replacing a key keeps the current selection. Check the destination
and billing details before submitting a key. When the chosen service fails,
the built-in search answers in its place, and **Check again** asks the service
whether it is back.

The server keeps the model and thinking time a person picks for a chat, so both are
the same on all their devices and in chat apps. In a shared chat everybody has
their own. A checkbox in the picker makes them the start of new chats, too.
Screen readers describe the current choice when the checkbox gets focus and
announce changes as you make them.

If the selected model disappears, chat
selects the agent's available default or the first available model; an empty list
keeps the draft and prevents sending until a model is available.

Run details now identify the models used and their token counts. Administrators
can also see which provider handled each response and whether it used a company
or provider key. The key itself stays private. Members see the selected model
name in the catalogue and a general failure message for a connection problem.
Streaming replies omit backend identifiers. In personal usage reports, older runs without
saved model choices count toward the totals only.

Deleting a conversation from its sidebar menu asks for confirmation before
removing its messages and workspace files. A failed deletion keeps the dialog
open for retry. Copies already kept in My Files or Shared are independent of
the conversation.

Business reports can split weekly or monthly revenue by technician or provider.
The chart and editable table use the same filtered rows. Rebuilds in a private
chat workspace can reuse a parsed spreadsheet after rereading its source bytes.

Business reports retain source precision in their numeric data and Excel formulas,
rounding monetary values only for display. Malformed amount cells are reported as
unreadable instead of having digits silently extracted. Conflicting currencies
across files, amount labels or explicit currency columns stop the build;
`--currency` supplies a unit for unlabeled inputs and does not convert money.
Date interpretation uses every input row; ambiguous sources and unusable dates
remain visible as warnings. Rechecking a saved report verifies its recorded input
hashes and saved figures, and requires an explicit rebuild when they differ.
Default actions prioritize review of any computed warnings before acting on
the figures; clean reports still offer business suggestions.
See the [business-report guide](skills/public/business-report/SKILL.md). Saved report preferences now use validated, revision-checked
read/save/patch/reset operations. A qualified synth’s storage retains them across
conversations; one-report overrides preserve saved defaults. Open the saved preference count in a report preview to see which choices applied to that draft. Independent procedure
and supplier examples plus an optional human-input plugin exercise the same
platform capabilities. See [consumer qualification and its evidence limits](docs/AI_EMPLOYEE_QUALIFICATION.md).


Historical report cards and their filing policy are supplied by the provider-installed
[compatibility package](backend/extensions/sources/hartmesh-legacy-report/README.md). The
distribution includes it in the locked extensions group; the example configuration
explicitly enables it. Existing operator configurations must add its `plugins:` entry
and restart to retain rich cards. The package also checks the latest delivered
report draft on the next ordinary web chat turn. If its live My files or Shared input has changed,
the reply names the file and offers a rebuild. Conversation attachments and imported
copies keep their original bytes. Disable or remove the package through the normal extension
lifecycle; the original report and downloads remain usable.


Business-report regeneration now captures one complete current product/tenant
presentation for all formats. New bundles retain its metadata, sanitized logo and
original chart draw values, preserve historical preferences and report facts, and
omit incompatible old formats. Old downloads keep their bytes. Operators mount
the tenant bundle read-only for new captures. See the
[offline presentation contract](docs/OFFLINE_REPORT_PRESENTATION.md).

Each business-report draft publishes as a complete directory under
`<report-root>/drafts/<bundle-id>/`, with its JSON, charts and requested formats.
Failed rendering preserves the preceding draft. Old bundles remain available;
removing them also removes their historical download links. Consumers should use
the new paths printed by the command. Report JSON and database schemas are unchanged.
Missing chart images are omitted from the report card; a new report revision
retries them without disrupting the rest of the report.

The workspace and built-in About panel use the product name. Generated reports
can use the company name, logo and colours from the tenant bundle.
When report identity is configured, new HTML and PDF reports show the product
name and optional logo. Their bundles omit provider details. See the
[report export guide](docs/OFFLINE_REPORT_PRODUCT_IDENTITY.md).
Members are directed to a company administrator when they need help. Provider
contact details and support references appear when the interface knows the
signed-in person is an administrator. Direct page fetching keeps its four
concurrent slots until extraction finishes, even after
cancellation, and converts HTML to Markdown off the Gateway's event loop.

Connections keep their credentials bound to the service hosts in use when they
were issued. When a catalogue update introduces a different destination, the
affected connection needs reconnecting. For a manually configured client, enter
its secret again in Change setup. Restoring the previous catalogue makes its
existing credentials usable again if they have been kept.

**Download all my data** is available from the account menu and from **Settings → Account**.
You can close the sheet while it prepares your download, return to download each
part, or delete the prepared download without deleting anything from your account.
It includes owned active and archived project definitions, their conversation
membership and active shelf documents,
plus saved server-side notification, model, chat-mode and reasoning preferences.
These accompany conversations, personal files, custom skills, memory, schedules
and agents. If you used Telegram, `telegram.json` holds your settings, your bots
without their tokens, and a list of what you did from them without its content;
a synth appears there only while you have access to it.
Each download checks your current access to included synth conversations and
Telegram synths. If you lose access, prepare a new export.
Deleted projects, trashed documents and other users' work are excluded. The
archive's README and manifest identify skipped files and the contents of each
download part.

With managed Compose storage enabled, the export reads conversation files,
My Files and current project documents from your assigned personal storage.
Custom skills and saved settings retain their existing storage. Company files,
Synth files, orphan folders and private processing files are excluded.
The export requires current personal-storage access through preparation and
download; missing or unverified storage refuses the export without using legacy
file folders.

The Gateway can list files presented by a finished answer and attach an independent copy to another conversation you own. A repeated attachment with the same name and bytes reuses the existing file. The agent Home attachment API requires explicit confirmation when the source is a personal conversation.

## Sister Projects

<img width="446" height="280" alt="image" align="middle" src="https://github.com/user-attachments/assets/077edef4-d560-41af-bb0d-d0a5f14fcc20" />

- [**LLM Space**](https://github.com/deer-flow/llm-space) - Meet our secret weapon behind DeerFlow — one desktop tool to prototype agent ideas, inspect each harness step, replay failures, and benchmark performance.

## BytePlus Agent Plan

The setup wizard includes an optional BytePlus model preset. Using its key for bundled image, slide and video skills requires a separate opt-in. Enabling that option makes the key available to commands in every configured sandbox. [Provider configuration](backend/docs/CONFIGURATION.md)

## InfoQuest

InfoQuest reader, web search, and image search use a 30-second HTTP connect/read
inactivity timeout. The crawl `timeout` and `navigation_timeout` settings remain
separate server-side options; they do not control the local HTTP timeout.

DeerFlow has newly integrated the intelligent search and crawling toolset independently developed by BytePlus — [InfoQuest (supports free online experience)](https://docs.byteplus.com/en/docs/InfoQuest/What_is_Info_Quest)

<a href="https://docs.byteplus.com/en/docs/InfoQuest/What_is_Info_Quest" target="_blank">
  <img
    src="https://sf16-sg.tiktokcdn.com/obj/eden-sg/hubseh7bsbps/20251208-160108.png"   alt="InfoQuest_banner"
  />
</a>

---

## Table of Contents

- [🦌 DeerFlow - 2.0](#-deerflow---20)
  - [Official Website](#official-website)
  - [HartMesh application](#hartmesh-application)
  - [Sister Projects](#sister-projects)
  - [Coding Plan from ByteDance Volcengine](#coding-plan-from-bytedance-volcengine)
  - [InfoQuest](#infoquest)
  - [Table of Contents](#table-of-contents)
  - [One-Line Agent Setup](#one-line-agent-setup)
  - [Quick Start](#quick-start)
    - [Configuration](#configuration)
    - [Running the Application](#running-the-application)
      - [Deployment Sizing](#deployment-sizing)
      - [Option 1: Docker (Recommended)](#option-1-docker-recommended)
      - [Upgrading an existing checkout](#upgrading-an-existing-checkout)
      - [Option 2: Local Development](#option-2-local-development)
      - [Startup Modes](#startup-modes)
      - [LangGraph Studio (Optional)](#langgraph-studio-optional)
      - [Docker Production Deployment](#docker-production-deployment)
    - [Advanced](#advanced)
      - [Sandbox Mode](#sandbox-mode)
      - [MCP Server](#mcp-server)
      - [IM Channels](#im-channels)
      - [Request Trace Correlation](#request-trace-correlation)
      - [LangSmith Tracing](#langsmith-tracing)
      - [Langfuse Tracing](#langfuse-tracing)
      - [Monocle Tracing](#monocle-tracing)
      - [Using Multiple Providers](#using-multiple-providers)
      - [Existing-Run Stream Actions](#existing-run-stream-actions)
      - [Personal Access Tokens](#personal-access-tokens)
  - [From Deep Research to Super Agent Harness](#from-deep-research-to-super-agent-harness)
  - [Core Features](#core-features)
    - [Skills \& Tools](#skills--tools)
      - [Exporting Custom Skills](#exporting-custom-skills)
      - [Claude Code Integration](#claude-code-integration)
    - [Private Knowledge Retrieval (RAGFlow)](#private-knowledge-retrieval-ragflow)
    - [Chat Archive](#chat-archive)
    - [Session Goals](#session-goals)
    - [Manual Context Compaction](#manual-context-compaction)
    - [Sub-Agents](#sub-agents)
    - [Sandbox \& File System](#sandbox--file-system)
    - [Agentic Browser Control](#agentic-browser-control)
    - [Context Engineering](#context-engineering)
    - [Reading a Referenced Conversation](#reading-a-referenced-conversation)
    - [Current Task Notes](#current-task-notes)
    - [Long-Term Memory](#long-term-memory)
  - [Recommended Models](#recommended-models)
  - [Embedded Python Client](#embedded-python-client)
  - [Projects](#projects)
    - [Project instructions](#project-instructions)
    - [Document shelf](#document-shelf)
    - [Archive read semantics](#archive-read-semantics)
    - [Trash](#trash)
  - [Scheduled Tasks](#scheduled-tasks)
    - [Preview cron occurrences through the API](#preview-cron-occurrences-through-the-api)
    - [Upgrade Notes](#upgrade-notes)
  - [Terminal Workbench (TUI)](#terminal-workbench-tui)
  - [Documentation](#documentation)
  - [⚠️ Security Notice](#️-security-notice)
    - [Improper Deployment May Introduce Security Risks](#improper-deployment-may-introduce-security-risks)
    - [Gateway Admin Is Equivalent to Code Execution](#gateway-admin-is-equivalent-to-code-execution)
    - [External Chat Message Roles](#external-chat-message-roles)
    - [Deployment Defaults](#deployment-defaults)
    - [Security Recommendations](#security-recommendations)
  - [Contributing](#contributing)
  - [License](#license)
  - [Acknowledgments](#acknowledgments)
    - [Key Contributors](#key-contributors)
  - [Star History](#star-history)

## One-Line Agent Setup

If you use Claude Code, Codex, Cursor, Windsurf, or another coding agent, you can hand it the setup instructions in one sentence:

```text
Help me clone DeerFlow if needed, then bootstrap it for local development by following https://raw.githubusercontent.com/bytedance/deer-flow/main/Install.md
```

That prompt is intended for coding agents. It tells the agent to clone the repo if needed, choose Docker when available, and stop with the exact next command plus any missing config the user still needs to provide.

## Quick Start

### Configuration

Only an administrator can set up the shared default agent. To set up your own
custom agent through the API, include its name in the run context.

Application SQL JSON writes normalize non-finite floats (`NaN`, `Infinity`, `-Infinity`) to `null` on SQLite and PostgreSQL, including DB-backed agent definitions and skill-mutation records. Existing rows are not rewritten.

With `run_events.backend: db`, caller-supplied ISO 8601 event timestamps are normalized to UTC before storage, preserving their instant when SQLite drops timezone information. Timestamps without an offset are treated as UTC. Previously stored timestamps are not rewritten.

Run event streams include `run.terminal` for the owning worker's confirmed final
Run status, while `run.end` continues to describe each root graph completion.
The run events API omits messages stored as plain text in `run.end` snapshots
for every reader, including administrators. These copies can contain private
memory searches. The run messages API provides the conversation.
Terminal publication is best effort; event persistence failure does not undo the
Run outcome or prevent stream completion. Recovery with built-in SQL Run and Event stores
sharing an engine uses one pooled connection for each guarded event write, so it
can publish with only one pool slot available. See [Run Event Stream](backend/docs/RUN_EVENT_STREAM.md#authoritative-run-outcome).

PostgreSQL async ORM connections and the offline command accept `postgres://`
and `postgresql://` URLs, including `?sslmode=disable` or `?sslmode=verify-full`.
SSL modes are preserved; conflicting `ssl`/`sslmode` settings are rejected.
Explicit `channel_binding` options are rejected because asyncpg cannot enforce
them. Synchronous psycopg and LangGraph DSNs retain their libpq options.

With a fencing-capable SQL RunStore and `DbRunEventStore`, host-authorized
producer writes validate the persisted Run incarnation, producer epoch and state
even with `run_events.producer_fencing: "off"`. Stale Journal flushes after
takeover or deletion may therefore be rejected in the default configuration.
On PostgreSQL, these writes hold the Thread Fence and RunRow lock through commit.
Checkpoint and branch history imports use a separate host grant bound to a
durable thread-operation reservation and the captured thread identity. Strict
mode permits these imports without treating synthetic turn IDs as admitted Runs;
deletion, reservation revocation or lease expiry invalidates their grant.
Messages preceding the first human input retain their existing synthetic turn 0.

On PostgreSQL, `run_events.producer_fencing: "strict"` additionally enables
database-level authorization checks against raw SQL and unaware legacy writers
after an offline cutover. The `"off"` setting keeps application-level producer
validation active. Before activation, the database INSERT trigger skips its
Thread/RunRow locks and retains a shared cutover lock until each INSERT
transaction ends. This does not remove the application locks above. Off-mode
event INSERTs require `READ COMMITTED` (also accepting PostgreSQL's `READ UNCOMMITTED`);
`REPEATABLE READ` and `SERIALIZABLE` are rejected to prevent stale policy snapshots
from bypassing activation. A write that loses a race with activation rolls back
with SQLSTATE `40001`; retry the entire transaction with strict producer authority.
Activation requires stopping every Gateway and using the offline cutover command;
all restarted Gateways must use the same cutover ID. This does not recover missing
terminal events. To activate:

1. Deploy this version everywhere with `run_events.producer_fencing: "off"`.
   Complete migrations 0049 and 0050 and recover previously active Runs, then
   drain admissions and completion hooks. A terminal Run status alone does not
   prove its producer has drained.
2. Stop every Gateway, Worker and other database client, including checkpointer
   pools and monitoring clients, and keep them stopped during activation.
3. From the repository root, using the installed backend environment, run:

   ```bash
   uv run --no-sync --project backend python backend/scripts/run_producer_fencing.py \
     --config config.yaml --cutover-id deployment-2026-10-27 --all-gateways-stopped
   ```

   The command refuses activation if other database sessions or pending/running
   Runs remain. Use a deployment ID that every Gateway will share.
4. Set `database.backend: postgres`, `run_events.backend: db`,
   `run_events.producer_fencing: strict` and
   `run_events.producer_cutover_id: deployment-2026-10-27` everywhere, then restart.
   Verify a new Run persists its initial event, Journal/Hook, delivery and terminal
   events and closes normally; unaware old writers must receive a database rejection.

Activation is durable: missing or mismatched cutover IDs and downgrades to `"off"`
or unsupported stores fail startup. This release requires controlled downtime;
it does not support a mixed-version rolling cutover. A crashed producer may stay
open until explicitly closed or revoked by authorized takeover/deletion; no
producer-expiry or terminal-reconciliation job is introduced.

Scheduled-task orphan recovery carries the captured Run incarnation and retention
revision when publishing delivery and terminal evidence, including in strict mode.
Unconfirmed publication is logged separately from the committed takeover; it does
not undo the recovered Run or queue a new publication attempt.

Operators can extend lead-agent, subagent, and DeerMem extraction prompts with
literal prepend/append configuration without editing source templates. See
[prompt overlays](backend/docs/CONFIGURATION.md#prompt-overlays).

Optional per-model [`request_admission`](backend/docs/CONFIGURATION.md#model-request-admission)
paces requests to help stay within provider request-per-minute limits.
It is disabled by default; see the linked guide to enable it.
Enabling it disables exposed SDK retries and the Claude and Codex adapters'
internal retry loops so middleware retries pass through request admission again.
Middleware retries also cover HTTP 529 overload responses.
A warning identifies `retry_max_attempts` values overridden by admission.

For Google's official Gemini OpenAI-compatible endpoint, use the
[Gemini reasoning profile](backend/docs/CONFIGURATION.md#gemini-via-googles-openai-compatible-endpoint).

For MindIE XML tool calls, see the
[argument parsing and newline compatibility guide](backend/docs/CONFIGURATION.md#mindie-xml-tool-arguments).
Tool-result recovery treats null and empty call IDs alike — including the
`"None"` and `"missing_tool_call_id"` spellings middleware producers use when a
provider call had no ID — preserving middleware guidance when a result can be
uniquely paired; ambiguous partial results remain rejected.
Both synchronous and asynchronous streams retain this compatibility: tool-enabled
streams simulate chunks from a non-streaming response, while no-tool streams stay native.
Newline compatibility preserves literal escapes inside backtick and tilde code
fences, including unclosed fences, in complete and streamed replies.

1. **Clone the DeerFlow repository**

   ```bash
   git clone https://github.com/bytedance/deer-flow.git
   cd deer-flow
   ```

2. **Run the setup wizard**

   From the project root directory (`deer-flow/`), run:

   ```bash
   make setup
   ```

   This launches an interactive wizard that guides you through choosing an LLM provider, optional web search, and execution/safety preferences such as sandbox mode, bash access, and file-write tools. It generates a minimal `config.yaml` and writes your keys to `.env`. Takes about 2 minutes.

   Both MiniMax presets preserve reasoning across tool calls and keep indentation
   in ordinary replies. If an older wizard generated your MiniMax profile with
   `langchain_openai:ChatOpenAI`, set its `use` field in `config.yaml` to
   `deerflow.models.patched_minimax:PatchedChatMiniMax` to enable this behavior.

   The wizard also lets you configure an optional web search provider, or skip it for now.

   Operators can also configure DeepSeek server-side web search in
   `config.yaml`, including thinking mode and citation excerpts. See
   [DeepSeek web search](backend/docs/CONFIGURATION.md#deepseek-web-search).

   Every configured `web_search`, `image_search` and `web_fetch` tool is wrapped when the tools are assembled, whichever provider serves it, so a failure reads the same for all of them, including a provider added later (one written as a function tool; a tool class is left as it is, with a warning). When the company refuses the key, a limit is reached, its server fails or does not answer, its reply cannot be read, the entry is misconfigured (no key, an invalid domain filter or a refused backend address), or the tool raises anything at all, the AI reads one fixed sentence and nothing else: the search is unavailable, do not retry it this turn, answer from what you know and tell the person the web could not be checked (for image search, continue without reference images; for fetch, the page could not be read). No company text, status text, account detail or exception message reaches the AI. Each failure writes one `ERROR` line from the `deerflow.community.search_guard` logger, `<tool> (<provider>) failed: <kind>`, followed by the status or the company's own code when there is one. The line never carries the question, the company's text or a key, and the providers no longer log their own failures. A search that finds nothing is not a failure: it returns its own empty list (`[]`, or `{"query": …, "total_results": 0, "results": []}` for Serper, Brave, Serply and Tencent Cloud WSA) and never an `error` key. A malformed HTTP-success payload (a non-object payload, a body that is not JSON, a container that is not a list, or a non-empty list holding no objects) is a failure, not an empty search, while non-object entries in an otherwise valid list are skipped in order so the valid rows survive. A page that refuses, does not exist or has no readable text is the page's failure, not the service's: `web_fetch` returns the usual `Error: could not fetch <url>: <reason>` refusal, with the reason in fixed words. Tavily search normalizes missing or null `title`, `url` and `content` to empty text, and Tavily fetch coerces a non-string `raw_content` to text before the truncation limit. Providers that have not been converted to this rule (Sofya, You.com, Webz, InfoQuest, Jina search, SpecStream and DeepSeek) keep their own replies, but a search reply with an `error` key, including their own `No results found`, now reaches the AI as the fixed sentence; DuckDuckGo's web and image search answer nothing found as an empty result. A fetch reply counts as a page when it is non-empty text, so an unconverted fetch still shows its own `Error: ...` text; an empty reply, an exception or a passed deadline reads as the sentence.

   Every guarded call also ends. It runs under a limit and is cancelled when it passes: 20 seconds for `web_search` and `image_search`, the provider's own retries included, and 60 seconds for `web_fetch`. `timeout` (seconds, 1 to 120) in the tool's `config.yaml` entry replaces the default for that tool. A `timeout` outside that range, or one that is not a number, stops the configuration from loading, and the error names the entry and the rule, never its values. The bundled searches use asynchronous clients, so cancelling a call also closes its connection. See [search and fetch failures and call limits](backend/docs/CONFIGURATION.md#search-and-fetch-failures-and-call-limits).

   Several providers, including You.com, GroundRoute, Webz, InfoQuest and Jsonify, initialize HTTPX clients in a worker thread so synchronous TLS trust loading does not block the agent event loop; requests and session cleanup remain asynchronous.

   DuckDuckGo and Serper support domain filters on search results. [Search source filters](backend/docs/CONFIGURATION.md#duckduckgo-source-filters)

   DuckDuckGo web search distinguishes execution failures from empty results: rate limits, timeouts, blocked requests, client-setup failures, SDK errors, and a missing `ddgs` dependency return a structured `DuckDuckGo search failed: ...` error, which the AI reads as the fixed unavailable sentence, while a genuinely empty result set is nothing found: an empty `results` list.

   Sofya web search and fetch contain malformed HTTP-success payloads in their own replies: a non-object payload, a `results` container that is not a list, or a non-empty list with no object entries returns the provider's format error, while non-object entries in an otherwise valid list are skipped in order. Missing, null, or empty results keep the existing "No results found" response.

   Unbrowse web fetch preserves the extracted text but prefixes a warning when the target page's HTTP status is 400–599, even when the scraping service itself returns a successful response. Empty-page errors retain that status too. Both messages include up to 500 characters of the reported final URL after removing any username and password; final URLs that cannot be parsed as HTTP(S) URLs with a host are omitted.

   The built-in SearXNG search tells its outcomes apart. Non-object entries in an otherwise valid page are skipped in order, each skip logged with its entry position, so the valid rows survive and provider-side drift leaves a trace. A reply that is no search reply (a body that is not JSON, a payload that is not an object, a `results` container that is not a list, or a non-empty list holding no object entries) is an `unreadable` failure, not an empty search. This matters most for a self-hosted instance: one behind a reverse proxy or captive portal answers an HTML or plain-text error page with HTTP 200, and reading that as an empty search ends a research loop as "no hits". When a search returns no results, page 1's `unresponsive_engines` and the instance's engine list for that category (read from `/config` and cached five minutes) decide the outcome. If every source answered, the result is empty (`[]`). If only some sources did not answer, the reply is `{"results": [], "note": ...}`, and the note says that finding nothing here does not show that nothing exists and that the search was incomplete. If no source of that category answered, it is a failure, logged as `web_search (SearXNG) failed: no_answer; sources: <name>: <reason>, …`, the same prefix as an instance that is down. An engine list that cannot be read counts as some sources silent, never as a failure. Results are results, whichever sources were silent.

   InfoQuest web and image search contain malformed HTTP-success payloads in their own replies: a `search_result` envelope that is not an object, or an `organic`/`top_stories.items`/`images_results` container that is not a list or that holds no usable entry, returns the provider's format error, while malformed entries in an otherwise valid payload are skipped so the usable rows survive. Missing, null, or empty containers keep the existing empty result. Format errors log the container or entry position only, without queries or payload values.

   InfoQuest web and image search screen result URLs through the shared public-URL policy and omit rejected rows. Responses without the required `search_result` envelope return a format error instead of exposing the raw provider payload.

   Jina, Browserless, and InfoQuest web fetches resolve relative links and image sources using the requested page URL (or a usable HTML base URL), so returned Markdown includes complete destinations. Link resolution preserves the surrounding HTML source, including malformed-page formatting.

   Direct Python calls to `web_fetch_tool` return `(content, artifact)` so Browserless can keep the target page's HTTP status out of page prose. Callers that previously expected a string should unpack the tuple; Agent tool calls continue to expose content and artifact through LangChain's tool result.

   Self-hosted Browserless, Crawl4AI, Firecrawl, and fastCRW fetch backends require outbound isolation from private, loopback, link-local, and cloud-metadata networks before setting `network_isolation_confirmed: true` on each tool. DeerFlow rejects private or unverifiable backends by default because those services handle redirects, DNS resolution, and subresources themselves. `allow_private_addresses` permits intentional internal target URLs and does not bypass the backend check. See [delegated fetch deployment](backend/docs/CONFIGURATION.md#delegated-fetch-backend-isolation); `make doctor` reports backend configurations that would be refused.

   Jina fetches support opt-in bounded retries via `max_retries` (default `0`) and `retry_budget_seconds` (default `30`) in the tool configuration. Valid `Retry-After` hints set a minimum wait for HTTP 429/503; 429 without a valid hint stays terminal. Hints that cannot fit the remaining budget stop retries. Local backoff remains randomized. Retries may increase upstream requests and cost; see [Jina fetch retries](backend/docs/CONFIGURATION.md#jina-fetch-retries).

   At DEBUG level, Jina emits one bounded crawl completion summary with attempts, elapsed/backoff seconds, outcome and stop reason. See [diagnostics](backend/docs/CONFIGURATION.md#jina-crawl-diagnostics) for configuration and correlation.

   Jina also accepts an opt-in `max_response_bytes` tool setting (positive integer; omitted/null disables it). It stops oversized decoded responses before extraction, with no partial success or retry. This leaves the 4096-character output cap unchanged and does not bound HTTPX decompressor allocations or wire bandwidth; see [response budget](backend/docs/CONFIGURATION.md#jina-response-byte-budget).

   Jina can also bound concurrent HTTP attempts and FIFO waiting with the opt-in `request_admission` tool extra. One immutable budget is shared across clients and agent threads in each process; replicas have independent budgets. See [Jina request admission](backend/docs/CONFIGURATION.md#jina-request-admission).

   Run `make doctor` at any time to verify your setup and get actionable fix hints.
   The setup wizard and health check support legacy terminal encodings, including
   Windows cp936, replacing unsupported characters so both commands can finish.
   If you are opening a GitHub issue about a local setup or runtime problem, run
   `make support-bundle`. The command prints reporter next steps, writes a
   `*-issue-summary.md` file to paste into the issue, a `*-issue-draft.md` file
   for AI-assisted issue filing, and an optional evidence zip under
   `.deer-flow/support-bundles/`. If a coding agent files the issue, start from
   the draft and replace every REQUIRED placeholder instead of inventing missing
   facts. Attach the zip only if a maintainer asks for it, or if the summary
   alone is not enough. Maintainers and AI triage tools can start with
   `triage.json`; the bundle includes redacted diagnostics and file manifests
   only, and does not include `.env`, raw conversation messages, or user file
   contents. Subprocess diagnostics are captured as UTF-8, with Python helpers
   emitting UTF-8 even on non-UTF-8 hosts and escaping unencodable characters.
   Thread manifests follow the local launcher's runtime paths: checkout `.env`
   values override shell exports, and a project-root override alone still uses
   `backend/.deer-flow` first. Simple variable references such as
   `DEER_FLOW_HOME="$PWD/backend/.deer-flow"` use the checkout as `PWD`;
   single-quoted references remain literal. If the checkout `.env` cannot be read or decoded
   as UTF-8, thread diagnostics retain shell exports and default storage paths. For standalone Gateway launches using `backend/.env`
   or `DEER_FLOW_ENV_FILE`, export the effective `DEER_FLOW_HOME` when collecting
   the bundle and ensure the checkout `.env` does not override it.
   Doctor's internal tool probes also decode UTF-8 with replacement for invalid
   bytes so the remaining diagnostic output stays available.

   When a thread manifest is requested, a nonempty `DEER_FLOW_HOME` selects the
   runtime data directory instead of stale checkout data. External data paths
   appear as `{DEER_FLOW_HOME}` in the report; file contents remain excluded.
   Runtime path settings also come from the checkout `.env`, with shell exports
   taking precedence. Relative paths resolve from the checkout as in `make dev`.
   Without an explicit home, a configured `DEER_FLOW_PROJECT_ROOT` selects its
   `.deer-flow` directory; external paths use that variable name in the report.

   > **Advanced / manual configuration**: If you prefer to edit `config.yaml` directly, run `make config` instead to copy the full template. Optional dependency auto-detection accepts UTF-8 configuration files with or without a byte-order mark (BOM). It checks an existing `DEER_FLOW_CONFIG_PATH` first, then `DEER_FLOW_PROJECT_ROOT/config.yaml`, before the checkout's default locations. Local startup also accepts the project-root configuration when the checkout has no `config.yaml`. See `config.example.yaml` for the complete reference including CLI-backed providers (Codex CLI, Claude Code OAuth), OpenRouter, Responses API, subagent runtime caps such as `subagents.max_total_per_run`, and more.

   Optional per-model pricing must use one currency across all priced models.
   DeerFlow disables Console cost estimates when currencies are mixed rather
   than presenting an invalid aggregate.
   For older runs without a per-model usage breakdown, Console attributes the
   recorded total and input token counts to the run's model.

   Models are no longer saved this way: at its first start with the wrapping
   secret the Gateway moves each saved model into the company's keys, with its
   name, its place and its request. A model whose provider the catalogue no
   longer describes, or that this release cannot build, stays in the
   saved-models file, and a disabled preset model saved with no key is dropped. All of
   them wait in the file while a key saved under Provider keys, or a company
   key, decrypts under neither secret. The saved-models API answers 409 to every save, edit
   and import; models are now added under the company's keys. What follows
   describes how an earlier release saved them
   ([the move](deploy/compose/README.md#keys-and-models-an-earlier-release-saved)).

   Administrators can open **Settings → Models** to select a provider and enter
   only its **API Key** and **model ID**. Endpoints, authentication and adapters are
   backend presets for OpenAI, Anthropic, DeepSeek, Alibaba Cloud Bailian/Qwen,
   Volcengine/Doubao, Moonshot/Kimi, Zhipu/Z.AI, MiniMax and StepFun. Region and plan-specific
   entries are explicitly distinguished. Arbitrary model IDs are accepted; internal
   names are generated automatically and remain stable when a model ID changes.
   Newly saved models are enabled and immediately refresh existing chat and Agent
   model selectors, without editing YAML or restarting the Gateway.

   Authorized administrators can discover and import provider catalogs through
   the Gateway's managed-model APIs. HartMesh keeps its existing model settings
   and picker; the upstream catalog dialog and picker filters are not exposed.

   The Anthropic setup and company-key presets mark eligible prompt blocks for
   caching and use the selected model's configured API key. Claude Code OAuth
   has a separate setup preset.

   The OpenAI preset routes `gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`,
   `gpt-6-sol` and `gpt-6-luna` through the Responses API for tool calling,
   with model-specific thinking and reasoning-effort defaults. Flash mode
   turns off reasoning for GPT-6.1 Terra, GPT-6 Sol and GPT-6 Luna.

   The Moonshot (China) preset recognizes `kimi-k3.1-pro` and
   `kimi-k3.1-pro-highspeed` with required thinking, image input and native
   `low` / `high` / `max` reasoning effort (default `max`). Thinking stays on
   even when a caller requests it off. Requests to the official endpoint omit
   the unsupported thinking switch and fixed sampling parameters. See the
   [model registration reference](backend/docs/CONFIGURATION.md#models-registered-through-the-web)
   for the image-input and parameter constraints.

   **Custom OpenAI-compatible** still supports existing/custom base URLs and
   unauthenticated endpoints. **Advanced settings** retains display name, token
   limits and vision overrides; unknown IDs do not receive invented capabilities.
   Leave the key blank on edit to retain it for the same connection. Switching
   provider or custom endpoint requires a new key, and preset models must be
   disabled before clearing their key. YAML models remain read-only.

   Connection testing uses the same model factory and protocol as chat, sends a
   bounded streaming tool-call request and never saves the draft. It may incur
   provider charges and does not verify every agent, vision or thinking workflow.
   Official DeepSeek custom endpoints retain their existing adapter; a proxy does
   not become DeepSeek merely because of its model ID. See the
   [Web model registration reference](backend/docs/CONFIGURATION.md#models-registered-through-the-web)
   for presets, compatibility, extension instructions and backup requirements.

   DeepSeek regression tests run offline with the normal backend suite. To verify
   the real provider explicitly, set `DEEPSEEK_TEST_API_KEY` in your environment
   and run from `backend/`:

   ```bash
   DEER_FLOW_RUN_LIVE_TESTS=1 uv run --no-sync pytest tests/test_managed_deepseek_live.py -q
   ```

   These opt-in tests send short requests to DeepSeek and may incur charges;
   they use temporary state, never save credentials to the deployment catalog,
   and are skipped in CI. `DEEPSEEK_TEST_MODEL` optionally selects a different
   DeepSeek model ID (default: `deepseek-flash`). The same tests can be run on
   unfixed and fixed revisions; success is always the expected result.

   If the chosen model gives no answer, the rest of the
   [model list](deploy/compose/README.md#operator-managed-models) replies for it,
   in an order the Gateway sets; a `fallbacks` list in the file is no longer used.
   A new run starts with the selected model again.

   YAML models remain read-only in this page and take precedence on name conflicts.
   Managed models are appended after YAML models; edits apply to new configuration
   snapshots, while active runs retain their existing snapshot. Disabling a model
   removes it from future selection/resolution, so update any custom-agent or scheduled
   task definitions that explicitly reference it before disabling it.
   Managed models are shared by the deployment, not personal API-key profiles, and
   remain subject to the existing model authorization policy.

   The encrypted catalog and a generated local encryption key are stored in
   `$DEER_FLOW_HOME/managed-models/` (default `.deer-flow/managed-models/`). Persist
   and back up the **whole directory**, restrict filesystem access, and share it
   across Gateway workers/replicas that should use the same catalog. The local key
   is protected by filesystem permissions; encryption does not protect against
   someone who can read both files. Losing the key requires restoring the backup.
   Reads and writes fail if the catalog cannot be decrypted, rather than replacing it.
   This storage is independent of the SQL backend and works with read-only YAML mounts.

   When several models are configured, open either model picker and use the
   star beside a model to favorite it. Favorites appear first in both the main
   chat and Side Chat pickers without changing either chat's selected or
   default model. They are stored for the signed-in user in the current browser,
   so they do not sync to another browser or device and do not require a startup
   setting. The compact favorites picker intentionally omits search and only
   adds favorite ordering to the two-line model list.

   The web chat's model menu flags "Default" and "Not answering now", and remembers a model only when you choose one.

   <details>
   <summary>Manual model configuration examples</summary>

   ```yaml
   models:
     - name: gpt-4o
       display_name: GPT-4o
       use: langchain_openai:ChatOpenAI
       model: gpt-4o
       api_key: $OPENAI_API_KEY

     - name: openrouter-gemini-2.5-flash
       display_name: Gemini 2.5 Flash (OpenRouter)
       use: langchain_openai:ChatOpenAI
       model: google/gemini-2.5-flash-preview
       api_key: $OPENROUTER_API_KEY
       base_url: https://openrouter.ai/api/v1

     - name: opper-claude-sonnet-4-6
       display_name: Claude Sonnet 4.6 (Opper)
       use: langchain_openai:ChatOpenAI
       model: claude-sonnet-4-6
       api_key: $OPPER_API_KEY
       base_url: https://api.opper.ai/v3/compat

     - name: api-route-gpt-6.1-sol
       display_name: GPT 6.1 Sol (API Route)
       use: langchain_openai:ChatOpenAI
       model: gpt-6.1-sol
       api_key: $API_ROUTE_API_KEY
       base_url: https://global.api-route.com/v1

     - name: gpt-5-responses
       display_name: GPT-5 (Responses API)
       use: langchain_openai:ChatOpenAI
       model: gpt-5
       api_key: $OPENAI_API_KEY
       use_responses_api: true
       output_version: responses/v1

     - name: qwen3-32b-vllm
       display_name: Qwen3 32B (vLLM)
       use: deerflow.models.vllm_provider:VllmChatModel
       model: Qwen/Qwen3-32B
       api_key: $VLLM_API_KEY
       base_url: http://localhost:8000/v1
       supports_thinking: true
       when_thinking_enabled:
         extra_body:
           chat_template_kwargs:
             enable_thinking: true
   ```

   OpenRouter and similar OpenAI-compatible gateways should be configured with `langchain_openai:ChatOpenAI` plus `base_url`. If you prefer a provider-specific environment variable name, point `api_key` at that variable explicitly (for example `api_key: $OPENROUTER_API_KEY`).

   [API Route](https://www.api-route.com) is also available in the setup wizard. It saves your key as `API_ROUTE_API_KEY` and uses the Chat Completions endpoint above. Model availability depends on your key's group and permissions; check the authenticated `GET https://global.api-route.com/v1/models` catalog before replacing the model in `config.yaml`, and use its returned ID unchanged without an upstream provider prefix.

   The `write_file` tool's output-budget hint uses the active model's effective `max_tokens`. Missing or unusable limits, including YAML `.inf`, `-.inf`, `.nan`, and values too large for the character estimate, omit this hint without failing tool assembly; provider-specific model validation still applies.

   To route OpenAI models through `/v1/responses`, keep using `langchain_openai:ChatOpenAI` and set `use_responses_api: true` with `output_version: responses/v1`.

   The lead agent also recognizes Responses output-token caps (`status: incomplete` with `incomplete_details.reason: max_output_tokens`), including streaming responses. It suppresses tool execution, removes the suppressed calls from later model requests, and preserves text and reasoning. A capped tool-call response includes a visible notice. Text-only output caps preserve the response and end the turn without unfinished-todo retries; other incomplete reasons retain their existing handling.

   When thinking is disabled on a legacy profile, blank `extra_body`, `thinking`, and nested `extra_body.thinking` keys in a `when_thinking_enabled` template are treated as absent during dialect inference. When thinking is enabled, template values are forwarded as configured.

   Models whose provider contract differs from DeerFlow's generic thinking/effort assumptions can declare a per-model mapping-valued `reasoning:` block (thinking `unsupported`/`optional`/`required`, the accepted effort values with aliases and a default, the payload dialect, and the reasoning-history requirement). The setup wizard's Z.AI GLM-5.3-Flash profile uses it: thinking stays on for every foreground and background call, and the effort selector offers the model's own `low`/`high`/`max` levels. Ollama's existing boolean `reasoning: true` remains a native provider setting and is forwarded to ChatOllama. When migrating a profile to a custom effort `path`, remove any old `reasoning_effort` setting from the profile and thinking templates; configuration validation rejects the leftover key. The chat UI drops a remembered provider-specific effort when switching to a legacy model that does not advertise it. Profiles without the block keep their existing provider behavior. See `config.example.yaml` for the shape and the equivalent manual configuration.

   For vLLM 0.19.0, use `deerflow.models.vllm_provider:VllmChatModel`. For Qwen-style reasoning models, DeerFlow toggles reasoning with `extra_body.chat_template_kwargs.enable_thinking` and preserves vLLM's non-standard `reasoning` field across multi-turn tool-call conversations. Legacy `thinking` configs are normalized automatically for backward compatibility, without modifying model defaults or caller-owned `extra_body` dictionaries; a reused dictionary can change the legacy switch between requests. If the endpoint reports a cumulative usage snapshot on every streaming chunk, set `cumulative_stream_usage: true` so DeerFlow converts those snapshots into per-chunk deltas; the option is disabled by default and leaves usage unchanged when a stable completion id is unavailable. Reasoning models may also require the server to be started with `--reasoning-parser ...`. If your local vLLM deployment accepts any non-empty API key, you can still set `VLLM_API_KEY` to a placeholder value.

   When prompt caching is enabled for a model configured with
   `deerflow.models.claude_provider:ClaudeChatModel`, DeerFlow preserves thinking
   and redacted-thinking history without placing cache breakpoints directly on
   those blocks. Extended-thinking tool follow-ups can keep using prompt caching.

   Claude Opus 5.5 and other newer Claude models can refuse earlier thinking when
   something before it changed, such as after a compaction. DeerFlow asks the
   API to leave out the thinking that no longer fits, so the chat goes on. When
   thinking is off, or `base_url` is an address not known to take this setting,
   such as your own gateway, DeerFlow sends no earlier thinking to these models.
   The same holds for a name that does not say which Claude model it is, such as
   `claude-prod`, unless the model entry sets `thinking`.
   If your gateway passes Anthropic's beta header and `thinking` settings on,
   add `betas: ["thinking-binding-controls-2026-08-01"]` to the model to keep the
   thinking that still fits.

   CLI-backed provider examples:

   ```yaml
   models:
     - name: gpt-5.4
       display_name: GPT-5.4 (Codex CLI)
       use: deerflow.models.openai_codex_provider:CodexChatModel
       model: gpt-5.4
       supports_thinking: true
       supports_reasoning_effort: true

     - name: claude-sonnet-4.6
       display_name: Claude Sonnet 4.6 (Claude Code OAuth)
       use: deerflow.models.claude_provider:ClaudeChatModel
       model: claude-sonnet-4-6
       max_tokens: 4096
       supports_thinking: true
   ```

   `ClaudeChatModel` normalizes manual extended-thinking budgets when `auto_thinking_budget: true` (the default). An omitted or null budget gets 80% of `max_tokens`, with a minimum of 1024 tokens. Explicit budgets must be integers of at least 1024 and, for ordinary thinking, strictly below `max_tokens`; output limits of 1024 or less fail locally. For supported manual interleaved thinking, configure tools and `betas: ["interleaved-thinking-2025-05-14"]`: the thinking budget may equal or exceed the positive output limit. See [Anthropic's interleaved-thinking rules](https://platform.claude.com/docs/en/build-with-claude/extended-thinking#interleaved-thinking-in-manual-mode) for supported models. `auto_thinking_budget: false` bypasses this normalization and validation; disabled and adaptive thinking are unchanged.

   - Codex CLI reads `~/.codex/auth.json`
   - Codex function tools preserve explicit `strict: true` or `strict: false` in wrapped or flat dictionary definitions. Missing or null settings keep the provider default. `bind_tools` applies the same conversion to dictionaries and `BaseTool` schemas.
   - Codex honors `tool_choice` in `bind_tools` and direct calls: `auto`, `none`, `required`, or a function name/selection. `any` and `True` mean `required`; `None` and `False` keep the provider default. Per-call choices override the bound policy. Bound choices are validated when binding; direct calls and overrides are validated before HTTP. `required` needs at least one function tool, and named selections must match a supplied function. `auto` and `none` also work without tools.
   - Completed Codex responses still return their text and tool calls when token usage is null, omitted, or empty; usage metadata remains unavailable.
   - The Codex model provider returns completed responses without waiting for the SSE connection to close. Failed or incomplete responses report the provider's error or reason; partial output is not returned as a successful answer. Non-object error details are reported as text.
   - `ClaudeChatModel` honors integer-second and HTTP-date `Retry-After` hints in its provider retry loop. Dates use UTC; past dates retry immediately, while invalid hints or delays beyond 24 hours retain local backoff.

   - Claude Code accepts `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_CREDENTIALS_PATH`, or `~/.claude/.credentials.json`
   - `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` accepts a UTF-8 token handoff and reuses it for later model instances in the same process. Undecodable handoffs are skipped so Claude Code can still try its override or default credentials file.
   - CLI credential JSON files accept UTF-8 with or without a BOM, independently of the host locale. `make doctor` accepts the same files when checking CLI authentication. Invalid text encoding is treated as an unreadable source; Claude Code can still try its default file after an invalid override.
   - ACP agent entries are separate from model providers — if you configure `acp_agents.codex`, point it at a Codex ACP adapter such as `npx -y @zed-industries/codex-acp`
   - A bare or absolute ACP agent `command` is resolved before the agent starts, so npm-installed launchers work on Windows too: `npx` or `mcode` is spawned as its `npx.cmd`/`mcode.cmd` shim instead of failing with a command-not-found error, and an absolute path such as `C:\Users\me\AppData\Roaming\npm\mcode` resolves to the `mcode.cmd` shim beside npm's extensionless shell script instead of failing with `WinError 193`. The lookup uses the `PATH` the agent subprocess will actually see (`acp_agents.<name>.env.PATH` when set, otherwise the Gateway's) and hands the spawn an absolute path, so a relative `PATH` entry cannot be re-interpreted inside the agent's own workspace. A relative `command` (for example `bin/mcode`) is used as configured, and a command that cannot be resolved is still reported with the install guidance below.
   - Each ACP agent's `timeout_seconds` (default: 1800) is one shared budget for initialization, session creation, and the prompt, starting after the subprocess launches. On timeout, DeerFlow aborts the invocation and closes the subprocess before returning an error. Workspace/MCP preparation and subprocess cleanup are outside this budget. A `TimeoutError` raised by the SDK before this deadline expires retains its own error message.
   - If an ACP agent exits before answering (for example because it is not authenticated or a configured argument is wrong), DeerFlow reports its exit code within a few seconds instead of waiting for `timeout_seconds`, and records the end of the agent's stderr in the Gateway log. Agent stderr is read continuously, so an agent that logs heavily cannot stall on a full pipe.
   - MiniMax Code speaks ACP directly. Install and authenticate it, then add it as an ACP agent:

   ```bash
   npm install --global @minimax-ai/code
   mcode login
   ```

   ```yaml
   acp_agents:
     mcode:
       command: mcode
       args: ["acp"]
       description: MiniMax Code for implementation, refactoring, debugging, and repository tasks
       auto_approve_permissions: false
   ```

   `mcode` must be on the Gateway process's `PATH`; installing it only on the Docker host does not make it available inside the Gateway container. DeerFlow invokes it through `invoke_acp_agent` in a per-thread ACP workspace and forwards enabled MCP servers. Keep `auto_approve_permissions: false` for untrusted tasks; enable it only when mcode must edit files or run commands and you trust the task.
   - On macOS, export Claude Code auth explicitly if needed:

   ```bash
   eval "$(python3 scripts/export_claude_code_oauth.py --print-export)"
   ```

   The exporter rejects malformed credential containers and non-string or blank access tokens before printing a token, emitting a shell export, or writing a credentials file. Valid tokens are exported unchanged, and file exports preserve the full credential container.

   API keys can also be set manually in `.env` (recommended) or exported in your shell:

   ```bash
   OPENAI_API_KEY=your-openai-api-key
   TAVILY_API_KEY=your-tavily-api-key
   ```

   `make dev` and `make start` read `.env` as data, never as a shell script, so a
   value means what the Gateway reads: `$$`, backticks and `$(...)` stay as
   written, and an unquoted value may contain spaces. `$NAME`, `${NAME}`,
   `${NAME:-default}` and an unquoted leading `~` still expand, and
   single-quoted values stay literal.

   </details>

For an explicit backend dotenv file, export `DEER_FLOW_ENV_FILE` before startup,
alongside `DEER_FLOW_CONFIG_PATH` if needed. For example, from `backend/`:

```bash
DEER_FLOW_ENV_FILE=/srv/deer-flow/stage.env DEER_FLOW_CONFIG_PATH=/srv/deer-flow/stage.yaml make gateway
```

Relative dotenv paths use the backend process working directory; absolute paths
work regardless of that directory. Existing process variables win. An unset
selector preserves default dotenv discovery; a specified empty, missing,
non-file or unreadable path fails startup. Explicit selection also fails when
`PYTHON_DOTENV_DISABLED` disables dotenv loading. Restart after changing the file.
This selects backend dotenv input only: shell launchers, Docker Compose and the
frontend retain their own environment loading. Values they already export win.
It does not select `ENV` profiles or isolate databases, storage or tenants.
See [backend dotenv selection](backend/docs/CONFIGURATION.md#backend-dotenv-selection).

Custom blob storage backends accept `blob_storage.backend: module.Class` or
`module:Class`, including a single `.py` module importable by the Gateway.
The selected class must implement `BlobStore`; backend options go under
`blob_storage.backend_config`. See [blob storage](backend/docs/blob-storage.md).

Viewed-image artifact URLs can use shared blobs when the serving Gateway lacks
the local file. This fallback requires an existing thread record accessible to
the caller; deleting that record revokes access even if checkpoint cleanup fails.
When blob storage is disabled, a missing local file returns 404 without loading
checkpoint state. Shared-store failures also return 404 and emit a warning with
the exception type, without backend error details.

### Running the Application

#### Deployment Sizing

Use the table below as a practical starting point when choosing how to run DeerFlow:

| Deployment target | Starting point | Recommended | Notes |
|---------|-----------|------------|-------|
| Local evaluation / `make dev` | 4 vCPU, 8 GB RAM, 20 GB free SSD | 8 vCPU, 16 GB RAM | Good for one developer or one light session with hosted model APIs. `2 vCPU / 4 GB` is usually not enough. |
| Docker development / `make docker-start` | 4 vCPU, 8 GB RAM, 25 GB free SSD | 8 vCPU, 16 GB RAM | Image builds, bind mounts, and sandbox containers need more headroom than pure local dev. |
| Long-running server / `make up` | 8 vCPU, 16 GB RAM, 40 GB free SSD | 16 vCPU, 32 GB RAM | Preferred for shared use, multi-agent runs, report generation, or heavier sandbox workloads. |

- These numbers cover DeerFlow itself. If you also host a local LLM, size that service separately.
- Linux plus Docker is the recommended deployment target for a persistent server. macOS and Windows are best treated as development or evaluation environments.
- If CPU or memory usage stays pinned, reduce concurrent runs first, then move to the next sizing tier.

#### Option 1: Docker (Recommended)

Requires Docker Desktop / Docker Engine and **Docker Compose v2.24+**
(`docker compose version`). Older Compose clients cannot parse the optional
`env_file` syntax in `docker/docker-compose.yaml` and `docker/docker-compose-dev.yaml`.

**Development** (hot-reload, source mounts):

```bash
make docker-init    # Pull sandbox image (only once or when image updates)
make docker-start   # Start services (auto-detects sandbox mode from config.yaml)
make docker-logs    # View logs
```

`make docker-start` starts `provisioner` only when `config.yaml` uses provisioner mode (`sandbox.use: deerflow.community.aio_sandbox:AioSandboxProvider` with `provisioner_url`). Direct Compose users can add `--profile provisioner` to the dev command for the same mode; the default stack does not require Kubernetes.
With `USERDATA_PVC_NAME`, sandbox data, extra mounts and Lark broker credentials share one `user-data` volume with separate `subPath` mounts, avoiding duplicate references to the same claim on NFS CSI drivers.

The Gateway reaches the provisioner over the internal service network. The public
nginx endpoint forwards API requests to the Gateway. Deployments that override
the Kubernetes API address should configure the certificate name and trusted CA
as described in the [provisioner guide](docker/provisioner/README.md).
Upgrade the provisioner before the Gateway. Remote cleanup requires the
Pod UID and a generation-specific deletion endpoint. A Gateway that cannot
verify Pod health or identity defers reuse until it can check again.

Docker builds use the upstream `uv` registry by default. The gateway image installs with `uv sync --locked`, and `uv.lock` pins `https://pypi.org/simple`, so `UV_INDEX_URL` has to keep that value: exporting a mirror such as `https://pypi.tuna.tsinghua.edu.cn/simple` fails the build with ``The lockfile at `uv.lock` needs to be updated, but `--locked` was provided`` (reproduce in an already-synced environment with `cd backend && UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple uv sync --locked --check`; if the environment itself is stale, `--check` reports that instead for either index, so use `uv lock --check` to see it without syncing). Installing from a mirror requires regenerating the lock or dropping `--locked`, and both change what the image installs, so keep the default index for a checkout you intend to contribute back. `NPM_REGISTRY=https://registry.npmmirror.com` is independent of this: it applies to the frontend image's `pnpm` install and to the gateway image's Lark CLI install (`@larksuite/cli`, which `backend/Dockerfile` installs with npm).

Local AIO sandbox control traffic is always direct: loopback/private addresses,
single-label cluster hosts, and Docker/Podman internal hostnames do not inherit
`HTTP_PROXY` or `HTTPS_PROXY`. External sandbox FQDNs and public IPs still
honor environment proxy settings.

After native runtime shutdown and MCP teardown, Gateway closes an initialized
sandbox provider, including AIO sandboxes first created by a worker-thread tool call.
It does not start an unused sandbox provider solely for cleanup.

Backend processes automatically pick up `config.yaml` changes on the next config access, so model metadata updates do not require a manual restart during development.

Configuration version 67 accepts optional `storage_spaces.plan` counts and GiB
capacities, synth limits under `agents_api`, and deployment-owned starting points
under `ui.roles`. The Compose bundle enables managed storage and synth provisioning
at the defaults. Other deployments configure their backing explicitly. A starting
point supplies instructions and settings for the owner to edit. See `config.example.yaml` for the fields and
[the changelog](CHANGELOG.md#unreleased) for the accompanying database schema changes.

The backend image includes an operator CLI for preparing and maintaining
typed storage pools. It checks disk headroom before preparation and supports
offline growth that preserves files; see [Storage Spaces](docs/STORAGE_SPACES.md)
for its privilege requirements and current scope. The Compose `storage-init`
one-shot uses a lightweight supervisor, disables bytecode writes, and logs its
cgroup memory peak and limit without changing preparation results.

Managed loop-backed Spaces reserve their full image capacity. New mounts use
`nodiscard`, and preparation disables deallocation on each verified loop device
so filesystem zeroing cannot release its reserved blocks. Gateway startup applies
this protection to existing mounts; verification refuses an unprotected device.
Generated fstab entries exclude Spaces from the standard scheduled trim service.
Existing pools need updated entries through `si fstab-sync` or
preparation; see [the trim policy](deploy/compose/README.md#fixed-image-trim-policy).
Preparation and `verify --repair` restore an image another trim emptied, keeping its
files. While an image fails verification, `/health` reads `incomplete` rather than
`ready`, and someone with no files yet sees a storage fault, not a shortage of seats.

With managed storage enabled, the backend also provides
`python -m app.gateway.agent_instances` for operator inspection and recovery.
Its commands list synths, report storage and execution status, verify slots,
close a sandbox, export files, assign an owner, delete an eligible synth,
acknowledge a replaced Docker host, and settle an interrupted file operation. Every response is one JSON line;
exit 2 means recovery or Gateway settlement remains unfinished. See
[the command guide](docs/STORAGE_SPACES.md#ai-agent-operator-commands) before recovery.

To close a synth’s sandbox, use the [Compose shell helper](deploy/compose/README.md#storage-and-agents)
`ai close-sandbox <instance-id>` or run
`python -m app.gateway.agent_instances close-sandbox <instance-id>` inside the configured backend image.
By default the command refuses to close a sandbox with running work. For an
older bundle, use `close-workspace`. Existing scripts can keep that spelling.

When a Home file change is interrupted, other synths can keep working while
the service checks the affected sandbox. Once active work ends, maintenance
can close that sandbox and check whether the file change took effect.
A new sandbox starts when needed. Closing stops background programs, which
can leave a file unfinished. The service restores access to a Home root
only after verifying its current synth, mounted volume, and private binding.
If an upload, edit, rename, or delete loses its response, **Check again** reads
the original operation's status. An unknown outcome calls for inspecting the
current files before submitting a new change.

If a file change has been pending for five minutes, the owner can open the
synth’s **Files** tab, inspect the affected path
and choose **Accept the files as they are**. This closes the sandbox and
keeps the files in their current state. A running program can leave a file
unfinished. A reply already in progress may still arrive. For a task,
check its status before continuing. Check the destination folder before
repeating the file change. The tab confirms when the synth can work again
after checking both the Home and execution availability. An interrupted
backup or restore needs support.

If a sandbox repeatedly loses access to its storage, the synth can remain unavailable. Ask the provider to stop the affected
sandbox and repair its Home.

Preparation also publishes a private `.native-creates` directory outside storage
views and temporary probes. Managed native chats now record each container request
before submission and verify its actual Docker identity before acknowledging it.
Unresolved requests survive restart, reserve capacity and block another native
create for the same account or container name. A start that fails before its
container request was sent removes its sidecars and networks and withdraws its
record, so the person's next try normally starts afresh. If Docker cannot confirm
they are gone, or the Gateway dies part way, the record stays and refuses that
account. A Docker command that timed out, a crash or a hard reboot can also leave a
proxy or network with no sandbox and no record beside it. The native census removes it
when the Gateway next starts, before anyone is admitted. Until then it refuses only
its own conversation. A set that could be holding storage is refused instead, which
stops everyone until it is resolved. Recovering a stuck record is manual; see
[the steps](docs/STORAGE_SPACES.md#qualified-linux-backing). Cancellation retains
verified containers for fenced cleanup. Operators must otherwise preserve the
directory alongside the pool; unsafe or unknown evidence refuses admission.
The journal also retains private teardown records for restricted sandboxes.
Unresolved records reserve capacity and fence matching owners, names and target
slots while positively unrelated work remains admissible.
Unconfirmed creation logs include bounded source locations, error codes and
attempt/submission facts, without exception text or subprocess payloads.

Managed native cleanup now reserves the opaque owner and exact physical slot
through final absence verification. Running and stopped containers across all
prefixes are checked; a held execution, foreign owner, unresolved request or lost
cleanup reply keeps the backing reserved. Qualified open-mode containers use the
existing fenced cleanup path with immutable Docker IDs. Restricted cleanup records
the actual primary, relay and networks before removing them. Partial cleanup
survives restart; ordinary reconciliation also resumes cleanup for active accounts
whose primary disappeared. Reclamation requires fresh absence of every original ID and name
and durable completion of its journal record.

After the operator releases an account's seat, startup and minute-based maintenance
can reclaim its deleted User Space before assigning storage to waiting accounts.
Reclamation waits up to five seconds for a brief owner or slot reservation conflict
to clear, then repeats the normal eligibility and containment checks in the same pass.
Held work, unverified storage or unconfirmed cleanup keeps the binding and role
reserved for a later retry. Confirmed reclamation empties that Space and makes its
slot available while preserving account provenance and the Space tombstone.

With managed storage enabled, missing or unverified backings leave the Gateway
running with durable history and Work records available. Startup logs report
storage and execution availability; failed Docker admission is retried every
minute. Delayed capacity checks preserve newer slot bindings and allocations
awaiting commit; uncertain slots remain reserved. Inventory changes and offline
growth take effect after a Gateway restart. Host reclamation has durable retry
support for deleted native Spaces authorized to discard backups; it renews roots
and preserves uncertain capacity. Account-release eligibility stays in the Gateway;
the storage and sandbox layers provide reusable containment and recovery primitives.

A managed Compose pool admits one native Gateway runtime at a time. Startup
retains an operator-created ownership lock until sandbox workers, storage tasks
and database shutdown finish. A missing or busy lock leaves native storage
unavailable and retries qualification; history remains available. Mountless
sandbox execution requires complete accounting and opened admission, even when
User or workspace storage is unavailable. Stop the existing Gateway before
starting another against its pool.
This ownership requirement applies to deployments with a managed storage plan.

Managed startup restores sandbox claims and inventories stopped and running
sandboxes, resident containers, relays and networks before opening execution
capacity. Untracked resources, uncertain preparations and live foreign leases
keep admission closed and preserve existing files and accounting. Work activation
reserves capacity before committing a new attempt; exact retries reuse its receipt.
A new activation waits for routine sandbox checks to finish.
Shutdown drains pending launches before stopping their workers. The existing
minute-long maintenance cycle retries qualification, closes eligible sandboxes
and completes authorized releases for every Space kind. Compose controls the
number of synths and their storage capacity.
Startup logs distinguish prepared storage from agent execution readiness. Failed
resident initialization logs bounded error types and source locations without
exception values or tenant contents, while agent execution remains unavailable.
Resident startup comparison tolerates Docker health and exec observations while
retaining checks for changes to identity, process state, configuration and mounts.
Mount records compare independently of list order, keeping every field and duplicate.
Confirmed sandbox loss uses exact Docker absence replies, including Docker 29,
then contains the original resources before admitting a replacement.
Healthy background reconciliation preserves confirmed execution readiness;
uncertainty or shutdown invalidates it and fences stale refresh results.
Readiness refusals log fixed causes and counts without tenant identifiers or payloads.
Reconciliation checks captured attachments under the sandbox lock. A confirmed
completed replacement permits one fresh scan; uncertain claims keep their charge.
An in-progress preparation is re-read under that lock and its deadline, so a
successful startup does not leave files or subsequent work temporarily refused.
Only an exact completed attachment with fresh sandbox proof qualifies.
Expired-run recovery wakes the existing maintenance loop. Consuming a failed
initializer schedules its next owned pass immediately; live peer leases stay
protected. Delayed startup readiness reports confirmed containment counts once.
Creation respects the configured allowance, counts unfinished and paused agents,
and assigns files from the matching kind of prepared slot. Exact creation retries
retain their identity and files. Default activation remains staged separately.

The management API supports synth lists filtered by ownership, role starting
points, activity and execution status, and paginated conversations. Access
permits running-work details; a conversation is read by the people in it. Role templates
come from the tenant bundle's optional `roles.json`, then the product pack's, then `ui.roles`;
an empty list deliberately removes the templates. Only enabled public skills are
offered. Templates carry no permissions.

People lookup requires an interactive session. It searches literal address
prefixes when registration is closed and exact addresses when registration is
open. Unfinished setup attempts appear separately from the normal agent list.
Their creator can remove them, and maintenance removes attempts older than 24 hours,
reclaiming any assigned Space after containment and cleanup are confirmed.

An operator hold or unavailable execution blocks new conversations, replies,
Work activations and lifecycle changes before durable admission. Current grants
are checked first; exact Work retries retain their recorded admission. Deleting
an agent or abandoning its lifecycle operation remains possible when only its
files Space is unverified. Generic Space actions cannot archive or delete the
files of an agent that still exists. Work records expose execution availability,
sandbox readiness and containment receipts; capacity counts include hidden
tasks while their details require access.

Deleting a synth marks its files deleted atomically, then tries to reclaim its
storage slot. The response reports `space_released`. Uncertain cleanup stays
charged for maintenance to retry. The owner can send `only_if_idle: true` to
refuse deletion while a run is in flight.

Releasing a disabled account deletes its private synths and marks their files for
cleanup. Shared synths keep their files and remain available to their colleagues. An unfinished
creation without a files Space is removed with its grants. Unknown cleanup
outcomes keep capacity charged until containment and release are confirmed.

Managed synth preparation records its original container, networks and
qualified mounts before activation. Reuse checks that same prepared environment.
If unrelated chat cleanup changes native accounting during that check, maintenance
requalifies and retries once without replacing the sandbox or interrupting its
running task. Unconfirmed ownership, resources or accounting keep execution closed.
Cleanup retains the original evidence and capacity charge until resource absence,
SQL closure and journal completion are confirmed. Interrupted cleanup retries
the original resources; a completed cleanup retry checks current absence without
issuing removal commands. Unfinished cleanup keeps backing administration and
release unavailable. Managed startup also finishes eligible original sandbox
cleanup when its attachment row is missing or already fenced. Recovery preserves
live runs and unfinished create requests, retries within a bounded pass, and
requires a fresh complete census before opening capacity. Ambiguous or changed
resources remain reserved for investigation.
After a recorded host replacement, startup can also finish cleanup of an absent
original sandbox before opening capacity. A remounted filesystem may have a new
device number, but its UUID, backing identity, paths and inodes must still match.
This completion checks the original resources by both ID and name, issues no
container removal commands, and keeps uncertain outcomes charged for retry.

Managed deployments refuse generic Space grant changes. User and Company storage
also refuse generic backup, restore, archive, delete and acceptance of uncertain
file state: their chat mounts require host containment. Recovery status remains
readable. An authorized administrator can rename storage or change its metadata
when its backing is unavailable; file operations still require verified storage.

Ordinary chats in an enabled, qualified storage deployment keep workspace,
uploads and outputs in the person's assigned User Space. My Files uses that
same Space; Shared uses a read-only company bind. Missing or unverified personal
storage lets the chat continue with text and reports files as unavailable.
Such chats clear prior upload context before calling the model, preserving text
without resolving personal file paths.
Unsupported storage credentials also run chats without files. Uploads and edits
stage privately on the qualified volume and report `files-full` with HTTP 507
when capacity or inode headroom is exhausted. Free room by deleting files or old
conversations. Artifact reads retain range requests and installed preview plugins.
The Gateway runs each installed preview in a short-lived worker. When previews
are busy, the file panel offers Retry and Download. Download opens the original
file even when a preview exceeds its budget.
Deleting a conversation confirms its containers are gone before removing its files.
Branching the latest turn copies workspace, uploads and outputs into a separate
quota-counted conversation; historical turns and chats without personal storage
copy message history without files. A failed branch rolls back its new files and
conversation records.
Managed chats also support Save/Share, project file promotion and listing, run
ZIP downloads, browser screenshots and skill installation from a conversation.
These operations use qualified storage and preserve existing files when names
collide. Sharing from My Files needs no conversation. Skill installation still
requires the provider's delegation for private skill management. Chats without
assigned personal storage report files as unavailable for these operations.

The Files page and ordinary chats explain whether files are being prepared,
unavailable or full. Personal file problems leave Shared usable; text-only chats
remain available while files are unavailable. A refused first message caused by
full files keeps its draft and closes that new chat's composer. A refused
attachment keeps the text and marks the file; removing it permits a text-only
send. Save and Share preserve files already copied when another file fails.
Administrators see the configured provider support link and a short diagnostic
reference where appropriate. Native downloads stream through the browser;
unrecognized responses leave the ordinary download link available for a manual
retry. Settings shows managed account seats and explains a full deployment;
storage-off deployments retain the existing account controls.

When a managed conversation has no file directory yet, full storage refuses its
first run with HTTP 507 before creating a run or opening its stream. Retrying an
already admitted request returns that run, even if storage subsequently fills.

Required CI starts the shipped Compose bundle and verifies all 27 storage and
agent journeys through its public entry point. Full-suite fixtures use disk-backed
temporary storage. Releases require signed candidate images and authenticated
exact-image acceptance for SQLite and PostgreSQL/Redis. Tenant-VM qualification
is separate infra/consumer work and is never performed while cutting a release;
an optional supplied receipt is strictly validated. CI's scripted model and runc
alias establish functional behavior; they do not attest gVisor behavior or the
tenant VM class. See [release validation](RELEASING.md).

The [Compose runbook](deploy/compose/README.md#storage-and-agents) describes
account assignment, seat release, pending cleanup and whole-disk snapshot restore.
Turning an account off retains its seat and files; permanent release uses the
operator account tool, and storage becomes reusable only after verified cleanup.
Releasing a seat also deletes the person's service connections and pending
sign-ins. The command reports how many connections it deleted and how many
cancellations the services confirmed. Company connections stay with the company.
Removing a person from a synth or turning off their account clears their personal
connection switches. Restoring access does not restore those switches.

`/api/features` reports storage readiness, account seats, synth allowances and the caller's file readiness. `/health` reports storage and agent
status without exposing counts or paths. Deployments can disable generic Space
creation while keeping host assignment available.

The Compose profile reads optional storage settings and runs a bounded
preparation step from the same pinned backend image. The defaults are ten seats,
ten synths overall, up to five owned by one person, and 1 GiB per slot. Setting
`HARTMESH_SYNTHS=0` keeps personal and company files enabled. The data disk must be a shared
mount even with those settings absent; see the
[Compose pre-flight check](deploy/compose/README.md#storage-and-agents). Gateway
startup uses the same image for a bounded mount-only call. Timed-out calls remain
owned through cleanup, and an unconfirmed removal keeps storage unavailable.
Docker storage admission now proves that the daemon sees the same pool and bound
files as the Gateway through a temporary read-only file probe. This proof is
separate from quota verification and sandbox network support.

Gateway runs use the top-level `recursion_limit` in `config.yaml` when an API
request does not provide one. The default is `100`; valid per-request values
take precedence, and `max_recursion_limit` (default `1000`) caps both. Changes
apply to the next run without restarting the Gateway. This top-level setting
applies to Gateway API and IM channel runs. A `recursion_limit` in an IM
channel's `session.config` takes precedence, and GitHub channel runs keep
their own floor. Embedded `DeerFlowClient` runs retain their own defaults and
per-call override paths. A run that reaches its limit stops with a plain message
that names up to five files it created in `/mnt/user-data/outputs` without
presenting them; send a message to continue. IM channels reply with the same
message.

A custom frontend can add an optional `context.client` to a Gateway run request:
a client name, capabilities such as `artifacts` or `charts`, and display
preferences. DeerFlow sanitizes it and passes the values to the agent as
untrusted, request-scoped hints, so skills can pick an output shape the client
can show. It is never an authorization or identity signal. See
[Create Run](backend/docs/API.md#create-run).
Client hints are omitted from stored run configuration and must be sent again
for each run; later runs, including server-started tasks, do not inherit them.
The checkpoint storage settings `database.checkpoint_channel_mode` and
`database.checkpoint_delta.snapshot_frequency` (default `10`) are exceptions:
both are frozen when the process first builds an agent (including through
`DeerFlowClient`) and require a process restart to change safely.

When updating thread state through the Gateway, an explicit `as_node` must
be a valid LangGraph node name. The API rejects reserved names before it
writes the checkpoint. See the [Gateway API](backend/docs/API.md).

In delta mode, a run selecting an older checkpoint reports an error before rewriting
state if either the selected checkpoint or the current head has pending tool
execution. For `Command(resume=...)`, other pending graph nodes also prevent the
rewrite, except for the synthetic input entry node. Resume pending work from the
latest checkpoint; to regenerate completed work, submit new input there. Full-mode
resumes and ordinary replay without pending execution keep their existing behavior.

For custom Redis cache prefixes, follow the [checkpoint history cache upgrade](docs/guide/deployment.md#redis-checkpoint-history-cache-upgrade) when upgrading.

The optional `database.checkpoint_cache` section (delta channel mode only)
caches materialized checkpoint histories: `type` is `memory` (default) or
`redis`, and `max_entries: 0` disables the cache. The `redis` backend is
Gateway/async-only; the sync TUI/embedded path supports `memory` only. The
cache is performance-only — results are identical with it disabled — so it is
never frozen and workers sharing one checkpoint database may safely run
different cache settings. Returned state snapshots have independent nested values,
so editing one cannot change later checkpoint reads. Redis thread cleanup treats a configured `key_prefix`
as literal text, including glob metacharacters, so deletion stays within that
namespace and thread. Redis rejects malformed write records on ingestion; malformed
or wrong-channel cached histories are rebuilt in full from authoritative checkpoints.
Seeds and write values remain opaque to the cache: these checks do not validate
schema-specific state contents.
Checkpoint reads, valid neighboring writes and optional-cache cleanup continue
even if a warning handler fails.

Gateway checkpoint cleanup runs when the next run wins durable same-thread
admission, before its first checkpoint read. It checks only the root head and
its parent, removes at most one metadata-only duration leaf without pending
writes, and preserves explicit checkpoint selections and delta replay state.
See [checkpoint operations](frontend/src/content/en/harness/checkpoints/operations.mdx)
for the retention constraints.

> [!TIP]
> On Linux, if Docker-based commands fail with `permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock`, add your user to the `docker` group and re-login before retrying. See [CONTRIBUTING.md](CONTRIBUTING.md#linux-docker-daemon-permission-denied) for the full fix.

**Production** (builds images locally, mounts runtime config and data):

```bash
make up     # Build images and start all production services
make down   # Stop and remove containers
```

Access: http://localhost:2026

`make up` waits for the Gateway `/health` endpoint before reporting success.
If the Gateway does not become healthy within the startup window, deployment
exits non-zero and prints the container status plus recent Gateway logs. The
production image starts from its already-built environment and never resolves
or installs Python dependencies at container startup.

Images built from a checkout never contain its local configuration:
`.dockerignore` keeps `config.yaml`, `config.yaml.bak`, `extensions_config.json`
and `mcp_config.json` (at the root or in the legacy `backend/` location), `.env`
and `.env*.local` files, local HTTPS keys (`frontend/*.pem` and `frontend-hm/*.pem`), and the credential
files the extension manager refuses inside `backend/extensions/sources/` out of
the build context. Compose mounts the config and passes the environment at
runtime, so pushing or sharing an image does not publish those credentials.
A locally built frontend image therefore no longer picks up `NEXT_PUBLIC_*`
values from `frontend-hm/.env.local`: `next build` inlines them into the client
bundle, Compose's environment reaches only `next start`, and `frontend-hm/Dockerfile`
takes no build arguments for them. The Docker stack serves the frontend and
Gateway from one nginx origin and needs none of them.

If `make up` reports an unwritable runtime home or an unreadable persisted secret
after `make docker-start`, run the printed `sudo chown -R <uid>:<gid> '<home>'`
recovery command and retry. The check honors secret overrides from the shell or
`.env`, accepts readable read-only secret files, and leaves `make down` available
without reading or generating secrets.

Production Docker commands can select a root dotenv profile with
`DEER_FLOW_COMPOSE_ENV_FILE=/srv/deer-flow/stage.env make up`. The same file
feeds Compose interpolation, Gateway/provisioner variables, and deployment
secret checks. YAML and runtime-state locations remain separate selectors;
see [production env files](backend/docs/CONFIGURATION.md#production-compose-env-files).

For persistent deployments, configure `database.backend` as `sqlite` or
`postgres`. The selected backend is shared by the LangGraph checkpointer,
LangGraph Store, and DeerFlow application data. The deprecated `checkpointer`
section, when present, overrides the first two for backward compatibility.

Gateway startup automatically repairs the missing run-change schema affecting
some existing databases (#5516). The repair preserves run history and existing
change positions; downgrading the repair to its predecessor also retains the
schema and positions required by that version.

For lightweight single-process event persistence, `run_events.backend: jsonl`
keeps Unicode message content intact, including line and paragraph separators.
Existing valid JSONL records remain readable without rewriting the files.

For per-call usage audits, an immediate LLM response replay with populated usage
updates both nested usage and top-level token counters, even if initial usage was absent or zero.
The original request, model, and status metadata stay intact; flushed events are
not rewritten. See the [run event contract](contracts/run_event_stream_contract.json).

The unified nginx endpoint is same-origin by default and does not emit browser CORS headers. If you run a split-origin or port-forwarded browser client, set `GATEWAY_CORS_ORIGINS` to comma-separated exact origins such as `http://localhost:3000`; the Gateway then applies the CORS allowlist and matching CSRF origin checks.

When fine-grained authorization is enabled, Live Browser connections require `threads:write` as well as ownership of the thread, even when only viewing frames: the same connection can control the browser. Permission checks run when connecting. Restart Gateway after upgrading to disconnect sessions admitted by older code.

The bundled Docker, local and Helm nginx configs proxy Live Browser WebSocket upgrades with a 600-second read timeout for quiet streams. Helm uses nginx's default connection and send timeouts for the in-cluster Gateway. Any additional Ingress or reverse proxy must also allow WebSocket upgrades.

No other site can show a page of the product in a frame: pages send
`frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN`, and the page for
choosing a password allows no frame at all. A reverse proxy in front does not
need to add either header.

The sign-in page shows the installation's password form, company sign-in
buttons, or both. It explains a refusal in the selected language. When the
server is away, the page offers a retry and returns to sign-in automatically
when it can connect. The sign-in, setup and sign-in return pages show the product
identity without service-provider branding.

Browser login uses `HttpOnly` session cookies. The login page offers a "Keep me signed in on this device" option that extends the browser session when the request is HTTPS (including trusted `X-Forwarded-Proto: https`) or localhost HTTP. The localhost exception uses the direct request `Host` and ignores forwarded host headers. Public HTTP deployments, including many temporary sandbox URLs, fall back to session cookies by default. DeerFlow never stores the password in browser storage; the UI may remember only the email address.

Local password changes invalidate prior browser sessions using an atomic database version increment. If credentials change during a password request, it returns a conflict and asks the user to sign in again. Login hash upgrades preserve concurrent account changes and session revocations.

OIDC/SSO authorization endpoints may include provider query parameters such as `?prompt=login`. The sign-in redirect preserves those parameters when adding the login request, including for configured `authorization_endpoint` overrides.

If an open workspace cannot reach its server, it keeps the current conversation
and draft visible. After two failed session checks, a status bar explains that
actions may not be saved or sent and shows the provider's public support link
when configured. The workspace checks the session every ten seconds during the
outage and as soon as the browser reconnects. “Connected again.” appears for
five seconds after a successful check. A confirmed expired session or verified
account or permission change still retires the old workspace. Server
authorization continues to check each request.

Password forms accept non-ASCII email addresses and trim surrounding email whitespace.
Sign-in requires at least six password characters; creating an account or choosing
a new password requires eight. These checks run before sending a request.
Passwords, including surrounding spaces, are submitted unchanged.

OIDC/SSO authorization endpoints may include provider query parameters such as `?prompt=login`. DeerFlow preserves those parameters when adding the login request, including for configured `authorization_endpoint` overrides.

After an SSO sign-in, DeerFlow returns you to the page that asked you to sign in instead of the default workspace. Opening the login page while already signed in does the same for its `next` target.

When your sign-in provider supplies a display name, HartMesh shows it alongside your email address in account and people lists. The name refreshes each time you sign in and is included in your account export. Password accounts can set or clear their name under **Settings → Account**. Without a name HartMesh shows your email address. Other people also see your email address in place of a name that looks like a different one.

Administrators look after accounts in **Settings → People**: they add people, turn accounts off and on again, delete them, and make other people administrators. Turning an account off ends its work and keeps its files; deleting is final. Where people sign in with a password, an administrator makes a link with which a person chooses their own. See [People: accounts, links and leaving](docs/guide/people.md).

DeerFlow still uses `Forwarded` / `X-Forwarded-*` headers to recover the browser-facing scheme and origin behind a proxy. The bundled nginx sets `X-Forwarded-Proto`, but preserves an upstream HTTPS value and does not overwrite every forwarded header. Configure the outer trusted proxy to replace or strip client-supplied forwarding headers before traffic reaches DeerFlow.

> [!IMPORTANT]
> The Gateway still owns active run tasks in process, so production defaults to a single Gateway worker (`GATEWAY_WORKERS=1`). Multi-worker deployments require Postgres, the Redis stream bridge (`stream_bridge.type: redis`), `run_ownership.heartbeat_enabled: true`, and `run_events.backend: db`; process-local memory/JSONL event stores cannot enforce singleton delivery receipts across workers. Kubernetes replicas run one worker per Pod, which the worker count cannot see: declare them with `deployment.multi_instance: true` (or `DEER_FLOW_MULTI_INSTANCE=1`, which deploy tooling such as a Helm chart can set from its replica count) so the startup gate enforces the same prerequisites instead of staying inert. Declared instances that store credentials (`channel_connections`, or MCP servers using the OAuth `refresh_token` grant, whose rotating tokens they share through the database) must also share one at-rest `DEER_FLOW_CREDENTIALS_KEY` (the Helm chart and `make up` generate it; back it up, see [backend/docs/CONFIGURATION.md](backend/docs/CONFIGURATION.md#credentials-encryption-key-deer_flow_credentials_key)). The bridge shares SSE delivery and bounded `Last-Event-ID` replay across workers. When a trimmed reconnect cursor cannot be verified for complete replay, or a subscriber that already established an empty-stream wait falls behind before its first delivery, Memory and Redis emit a machine-readable SSE `gap` event instead of silently returning a partial replay; the Web UI reloads durable thread/event state and resumes from the retained tail. The Memory bridge can replay without recovery when the cursor is its exact last evicted event: every successor is still retained. Older or unverifiable evicted cursors still trigger recovery. An already-observed Redis stream removed during replay also signals a gap, so slow subscribers reload durable state instead of heartbeating forever after cleanup. Redis also tracks terminal stream producers with a short lease: if a worker dies after committing a terminal run status but before publishing END, SSE and `/wait` finish after the lease expires instead of waiting for the retained stream's TTL. Lease reconciliation marks runs from dead workers as errors, persists their delivery receipts, publishes the terminal stream marker, schedules retained-stream cleanup, and updates the affected thread status. Redis END publication is atomic and idempotent: owner and recovery retries confirm an existing marker without appending another, events cannot be appended once END is the stream tail, and an unowned recovery retry after cleanup does not recreate the stream. Legacy streams with an earlier END followed by late data can still accept data. The Redis compatibility scan (`stream_bridge.legacy_end_scan_enabled: true`) also runs on first END publication; disable it only after old writers stop and all legacy replay buffers expire or are removed, then restart every Gateway to use tail-only END detection. SSE, `/wait`, and internal stream consumers use `stream_bridge.heartbeat_interval_seconds` (default `15`) for idle liveness checks; changing it requires a Gateway restart. Malformed Redis reconnect IDs live-tail new events instead of replaying the retained buffer, and the rolling retained-buffer TTL (`stream_ttl_seconds`) remains a cleanup safety net rather than a run timeout. Failed-login locks for `POST /api/v1/auth/login/local` are per process by default; set `auth.local.lockout_store: redis` on every replica so they share one lock per account and the administrator unlock reaches all of them. IM chat-to-thread bindings live in the shared `channel_thread_bindings` table whenever the application database is SQLite or Postgres (an existing `channels/store.json` is imported once at startup and renamed `store.json.migrated`); IM bot credentials entered in the web UI live in the shared `channel_runtime_configs` table, encrypted with `DEER_FLOW_CREDENTIALS_KEY` (an existing `channels/runtime-config.json` is imported once and then deleted), so a save on any instance reaches the provider's connection within one lease renewal; each provider's platform connection is held by one instance through the shared `channel_leases` table — `channels.leader_lease` (default `auto`, on wherever the multi-process signal is) hands it to another instance when the holder dies, and the startup gate refuses `enabled: false` while an IM channel other than GitHub is enabled (see [IM channel leader lease](backend/docs/CONFIGURATION.md#im-channel-leader-lease-channelsleader_lease)); follow-up buffers still need their own multi-worker coordination. To try this topology on one machine, `make dev-multi` starts two Gateways on shared Postgres, Redis and `DEER_FLOW_HOME`, and `make dev-multi-check` runs the cross-instance checks; see the local two-Gateway harness in [backend/docs/CONFIGURATION.md](backend/docs/CONFIGURATION.md#local-two-gateway-harness).
>
> The producer-lease recovery behavior above is gated by `stream_bridge.producer_lease_recovery_enabled`. Keep it disabled while old Gateway binaries or their runs remain; enable it on every instance only after the writer rollout and drain complete.
>
> With run ownership heartbeats enabled, terminal success requires acknowledgment
> from that worker's own durable write. Run creation and replacement serialize
> per conversation: a slow admission does not hold the manager-wide lock needed
> by another conversation's cached run reads or heartbeat snapshots. Their own
> Store I/O can still encounter database or pool contention. New runs remain
> hidden until their initial Store write succeeds. A matching database row alone cannot
> confirm success, and completion metadata cannot retry a rejected terminal
> transition. Each run renews independently, so a stalled store operation does
> not delay other runs. If acknowledgment remains unavailable when the last
> confirmed lease expires, the worker stops conservatively even if its commit
> actually reached the database. Expired leases cannot be renewed.
> Interrupt-and-replace admission acknowledges only the old runs actually claimed
> by its atomic transaction. Rollback keeps renewing its acknowledged interrupted
> row until restoration and the separate final error commit finish. An
> active-only renewal that raced that admission gets one bounded retry after the
> interrupted acknowledgment, without weakening the owner or live-lease checks.
> A failed renewal leaves a local expiry guard armed. Shutdown bounds its wait for orphan
> recovery, but cancellation-resistant storage may still be using its resources.

>
> The local two-Gateway harness disables IM providers under both `channels` and `channel_connections` by default. `DEERFLOW_MI_KEEP_CHANNELS=1` preserves them; `channels.leader_lease` stays as configured.
>
> A new streaming run starts at the first event, even if the request carries
> a cursor from an older run.
>
> Cleaning up an in-memory run stream, or closing its bridge, releases retained
> payloads and signals a replay gap to subscribers with unfinished replay. They
> reload durable state instead of waiting on a detached buffer or consuming stale
> history. Established readers that fully consumed a terminal stream retain their
> normal `end` signal. A new reader whose initial attachment loses the race with
> cleanup receives a gap so it can recover the saved result.
> If the run itself has also left the local cache, authorized observers can
> still recover its saved result. Reconnect with a valid `Last-Event-ID` to
> receive a single `gap` with empty bounds, then reload the durable run and
> thread state. Closing an observer or a same-key stream retry leaves the
> original run active.
>
> In-memory stream events retain the payload as it was published. Reusing a
> producer's data object or editing a received event does not change another
> subscriber's output or reconnect replay.
>
> During SSE replay-gap recovery, the Web UI preserves a reconnect pointer claimed by another run while durable state is loading. An older recovery cannot overwrite that pointer when it rejoins its own stream. Even a stale foreign pointer is preserved, so the next reload may first check that run before active-run recovery rejoins, adding a reconnect cycle.
>
> Store-only SSE and `/wait` consumers can finish after a heartbeat when run-manager
> or scheduled-task reconciliation recovers a dead worker's run, even if no END
> marker was published. Ordinary completions still wait for END to preserve tail events.
> An already-observed Redis stream removed during replay signals a `gap`, so slow subscribers reload durable state instead of heartbeating forever after cleanup.
>
> In single-process JSONL deployments, cancelling an admitted event-store mutation waits for its background file I/O, rollback, and bookkeeping to settle before releasing the thread write lock. This prevents an older cancelled write from recreating deleted records or rolling back a later successful write. Cancellation can therefore wait on slow storage; it does not stop an in-flight filesystem operation. Callers still waiting to acquire the lock can cancel without starting a mutation. A batch spanning multiple threads drains its current thread group before propagating cancellation; subsequent thread groups do not start.
>
> After a run publishes its terminal stream marker, its process-local `RunRecord` remains available for the existing five-minute grace period before cleanup; durable run history remains available through `RunStore`, while the stream bridge retains its delivery tail on its separate cleanup schedule.
>
> SQL terminal writes use bounded recovery and confirm committed state before another conditional transition. While ownership remains confirmed, exhausted persistence recovery ends the stream with `run_state_unconfirmed`; the chat accepts a new turn after durable settlement. A rejected ownership fence leaves failure reporting to the current owner. Restore database access and restart the affected Gateway if automatic recovery cannot settle the run. See [terminal write recovery](backend/docs/TERMINAL_WRITE_RECOVERY.md) for ownership fences, timing and operator steps. Account-disable commands continue reporting unconfirmed runs as exit 2.
>

> With in-memory run storage, replacing a run snapshot under another thread removes its previous thread membership. Old-thread history and usage queries exclude it, and deleting the old thread preserves the reassigned run.
>
> Run cancellation may land on any Gateway worker. A non-owning worker now persists the interrupt or rollback request for the live owner, which observes it during lease renewal and performs the normal cancellation flow; load-balancer routing alone no longer produces a 409. The first accepted action wins even if a retry lands on the owner, and accepted cancellation competes atomically with owner completion. Dead owners still follow lease takeover and orphan recovery. Cancellation latency is therefore bounded by the lease heartbeat interval.

> Cancelling a model recovery probe, including while it is queued or waiting to retry, lets the next call check whether the provider has recovered. Cancellation does not count as a provider failure or release another call's active recovery probe.
>
> Model retries honor valid provider `Retry-After` hints up to 24 hours, including waits longer than the local backoff cap. Malformed, non-finite, or over-limit hints use normal backoff instead. This applies to numeric and HTTP-date hints in LLM error handling and Codex's retry path, and integer-second hints in Claude's retry path. Codex prioritizes numeric `retry-after-ms` hints; past HTTP-date hints retry immediately.
>
> With lease heartbeat enabled, a transient RunStore renewal error is retried only until the last confirmed lease expires; the stale worker then cancels local execution and suppresses checkpoint, completion-hook, delivery-receipt, and thread-status finalization. A remote tool side effect already in flight may still be outside local cancellation.
>
> Reconciliation uses an atomic takeover claim that re-checks the lease after candidate selection, so a successful owner renewal wins over orphan recovery and only one reconciler can report a run as recovered. When multiple Gateway workers share the Docker/AIO or E2B sandbox backend, also configure `sandbox.ownership.type: redis`; E2B uses the leases during background startup and periodic reconciliation so duplicate/orphan cleanup cannot terminate a live peer's sandbox.

See [CONTRIBUTING.md](CONTRIBUTING.md) for detailed Docker development guide.

#### Upgrading an existing checkout

Read the release's [schema changes and upgrade notes](CHANGELOG.md) first.
Keep `config.yaml`, `.env`, and `extensions_config.json`. Stop the services you
currently use, run `git pull --ff-only`, then start the same mode again. Do not run
`make config` or `make docker-init` again for a routine source upgrade. If the new
version requires configuration changes, run `make config-upgrade` before restarting.
If you have only run Docker, first run `(cd backend && uv sync --locked)`.
See [the development guide](CONTRIBUTING.md#development-environment-setup)
for the commands for each mode.

Participants can rename a synth conversation even while the synth is paused.
The web client sends the title to `PATCH /api/threads/{thread_id}`. The title
changes for everyone in the conversation. Pins and archive choices are personal.

When you start a run with `/runs/wait`, the response belongs to that run even
if someone finishes another turn first. If the Gateway cannot verify the run’s
checkpoint, it returns the run status and error fields. A same-key retry also
returns status. See the [run API](backend/docs/API.md#create-run).

To continue a thread paused at a static `interrupt_before` or `interrupt_after`
breakpoint, submit `input: null` (or omit `input`) to its `/runs`, `/runs/wait`,
or `/runs/stream` endpoint. This continues pending graph work with the source
turn's knowledge scope from the selected checkpoint (the head by default).
An explicit empty object is new input, not a continuation; dynamic interrupts
still require `command.resume`. In delta mode, historical continuation rejects
rewrites that would discard pending execution; continue at the head instead.
Continuations retain the checkpoint's MCP `background_tasks` projection; only
dictionary input refreshes it from the task repository.
Old null-input runs stored as `{}` cannot safely match a keyed null-input retry
after upgrading and return 409. Check the original run before submitting a new key.

When rolling out the resume-command idempotency fix across multiple Gateway
workers or Pods, route **all keyed resume submissions and retries** (`command.resume`
with `Idempotency-Key`, on thread-scoped `/runs`, `/runs/stream`, or `/runs/wait`)
only to upgraded workers until every worker serving these endpoints is upgraded.
Older workers ignore the private resume identity and compare only `input`: with
`input: null`, retrying `deny` can incorrectly reuse an earlier `approve` run.
If the load balancer cannot isolate upgraded workers, pause keyed resume traffic
until the rollout finishes, or stop all old workers before restarting on the new
version. The additive database migration keeps old run-history readers compatible;
it does not make old workers safe for resume admission. An upgraded worker returns
409 when retrying an identity-less legacy resume run, even for the same decision;
inspect that run and the current thread state before deciding to submit a new
action. See the [run API contract](backend/docs/API.md#create-run).

Custom run stores must explicitly support every supplied idempotency field.
Keyed input and resume requests return HTTP 503 before run admission when the
store cannot guarantee that support. The built-in Memory and SQL stores support
both fields; older custom stores with an explicit `idempotency_key` parameter
continue to accept keyed input requests.

Gateway runs also assign IDs to input messages that omit one before storing the
run record and invoking the graph. This keeps the message visible as one turn
when the Web UI reconnects to an active run started by an API client. During a
rolling upgrade, route keyed runs with ID-less input and their retries to
upgraded workers until all Gateway workers are upgraded; older workers may
reject those retries with 409. See the [run API contract](backend/docs/API.md#create-run).

#### Option 2: Local Development

If you prefer running services locally:

Prerequisite: complete the "Configuration" steps above first (`make setup`). `make dev` requires a valid `config.yaml` in the project root. Set `DEER_FLOW_PROJECT_ROOT` to define that root explicitly, or `DEER_FLOW_CONFIG_PATH` to point at a specific config file. With `make dev`, runtime state defaults to `backend/.deer-flow`. Set `DEER_FLOW_HOME` to move it. Skills default to `skills/` under the project root. Set `DEER_FLOW_SKILLS_PATH` to move them. Run `make doctor` to verify your setup before starting.

Configuration checks and agent-storage migrations use the installed backend environment through `uv run --no-sync --project backend` from the repository root. This preserves relative runtime paths and installed optional dependencies; see the [setup checks](backend/docs/SETUP.md#steps) and [agent-storage migration](backend/docs/CONFIGURATION.md#agent-storage).

On Windows, run the local development flow from Git Bash. Native `cmd.exe` and PowerShell shells are not supported for the bash-based service scripts, and WSL is not guaranteed because some scripts rely on Git for Windows utilities such as `cygpath`.

The documented root `make` commands invoke repository `.sh` files through Bash
explicitly. They therefore continue to work from source archives or filesystems
that do not preserve POSIX executable bits. When calling a script directly from
such a checkout, use `bash ./scripts/<name>.sh ...`.

1. **Check prerequisites**:
   ```bash
   make check  # Verifies Node.js 22+, pnpm, uv, nginx
   ```

   The local `make check`, `make install`, `make dev`, and `make start` entry points use a direct `pnpm` executable when available and otherwise fall back to `corepack pnpm`. With native Windows Python, the shared runner checks `pnpm.cmd` before the generic `pnpm` lookup, which follows `PATH`/`PATHEXT` and may select an `.exe` or `.bat` in the same or an earlier PATH directory. The Corepack fallback likewise checks `corepack.cmd` before `corepack`. POSIX Python keeps the generic names first, including when running under MSYS/Cygwin. The runner and diagnostics resolve repository paths absolutely, so these checks work regardless of the caller's current directory. HartMesh callers select `--project frontend-hm`, so Corepack runs from that app and honors `frontend-hm/package.json`; enabling a global pnpm shim is not required.

   `make check` decodes tool diagnostics as UTF-8 and preserves Unicode pnpm
   errors on non-UTF-8 hosts. Invalid output bytes are replaced so the checker
   can report dependency failures instead of aborting while decoding output.

2. **Install dependencies**:
   ```bash
   make install  # Install backend + frontend dependencies + pre-commit hooks
   ```

   Hook setup calls pre-commit through uv, so uv's tool directory need not be on `PATH`.

3. **(Optional) Pre-pull sandbox image**:
   ```bash
   # Recommended if using Docker/Container-based sandbox
   make setup-sandbox
   ```
   Reads the configured sandbox image from UTF-8 `config.yaml`, with or without a leading BOM, using LF or CRLF line endings.
   On macOS, a successful Apple Container pull completes this step even when Docker is not installed. If Docker is available, its image is also pulled.

4. **Start services**:
   ```bash
   make dev
   ```

   Local nginx writes temporary files under the checkout's `temp/` directory.

5. **Access**: http://localhost:2026

6. **(Optional) Load sample memory data for local review.** To replace main chat facts for every registered user in a disposable review environment:

   ```bash
   cd backend
   uv run python ../scripts/load_memory_sample.py --all-users
   ```

   Bulk mode supports SQLite/PostgreSQL user registries, creates a distinct timestamped backup directory for every import under `.deer-flow/memory-sample-backups/`, and rejects the non-persistent `database.backend: memory` mode. See [backend/docs/MEMORY_SETTINGS_REVIEW.md](backend/docs/MEMORY_SETTINGS_REVIEW.md) for the complete review flow.

Local services always use their internal ports (`8001`, `3000`, and `2026`).
The root `.env` variable `PORT` configures only the published Docker ingress;
it does not change the Next.js port used by `make dev`.

Local startup waits up to 30 seconds for the Gateway port. On a slow cold start,
set a longer wait without editing the launcher:

```bash
DEER_FLOW_GATEWAY_STARTUP_TIMEOUT=240 make dev
```

The value must be a positive integer in seconds. You can also set it in the
root `.env`, whose value takes precedence over the shell. It applies to local
`make dev`, `make start`, and their daemon variants, not Docker health checks
or LLM request timeouts. Check `logs/gateway.log` for startup errors before
increasing the wait; an expired deadline still stops the services.

#### Startup Modes

DeerFlow runs the agent runtime inside the Gateway API. Development mode enables hot-reload; production mode uses a pre-built frontend.

| | **Local Foreground** | **Local Daemon** | **Docker Dev** | **Docker Prod** |
|---|---|---|---|---|
| **Dev** | `./scripts/serve.sh --dev`<br/>`make dev` | `./scripts/serve.sh --dev --daemon`<br/>`make dev-daemon` | `./scripts/docker.sh start`<br/>`make docker-start` | — |
| **Prod** | `./scripts/serve.sh --prod`<br/>`make start` | `./scripts/serve.sh --prod --daemon`<br/>`make start-daemon` | — | `./scripts/deploy.sh`<br/>`make up` |

| Action | Local | Docker Dev | Docker Prod |
|---|---|---|---|
| **Stop** | `./scripts/serve.sh --stop`<br/>`make stop` | `./scripts/docker.sh stop`<br/>`make docker-stop` | `./scripts/deploy.sh down`<br/>`make down` |
| **Restart** | `./scripts/serve.sh --restart [flags]` | `./scripts/docker.sh restart` | — |

Local and Docker development stop commands also stop running sandbox containers
whose names start with `deer-flow-sandbox-`. Containers with that text elsewhere
in their names are left alone.

`make start` and `make start-daemon` rebuild the frontend with `next build` on
every run. To reuse the last build instead, pass `SKIP_FRONTEND_BUILD=1` (or add
`--skip-frontend-build` when calling `./scripts/serve.sh --prod` directly). This
is opt-in: it fails fast when `frontend-hm/.next` has no completed build.

Gateway owns `/api/langgraph/*` and translates those public LangGraph-compatible paths to its native `/api/*` routers behind nginx.

Cold agent imports during run creation use a dedicated worker pool, keeping
unrelated Gateway requests responsive while the agent stack loads. A failed
factory import prevents the run from being admitted.

For a read-only demo without the Gateway, run `make build-static` from `frontend-hm/`,
then `HOSTNAME=127.0.0.1 PORT=3000 node --env-file=.env .next/standalone/server.js`
from the same directory. The build includes public demo assets and resolves
supported demo API reads locally; writes are unavailable. This mode opens a
bundled demo conversation instead of the authenticated workspace.

#### LangGraph Studio (Optional)

The default `make dev` topology uses DeerFlow's Gateway-embedded runtime and
does not require LangGraph Studio. To inspect and test the registered lead-agent
graph with the standalone development server, run the command from `backend/`
so the CLI discovers `langgraph.json`:

```bash
cd backend
uv run langgraph dev --allow-blocking
```

The command prints the local API and Studio UI URLs. This in-memory server is
for development and testing only. The flag permits DeerFlow's synchronous
configuration and graph-factory setup during local Studio requests; it must not
be treated as a production-server setting. Local Studio authentication is
handled automatically, so the connection does not require custom headers. Use
DeerFlow's documented production startup modes or a supported LangSmith
deployment for production workloads. Assistant ownership and provenance in this
standalone mode are server-owned: Studio can discover registered graphs and the
assistants it creates, and normal assistant-version selection remains available.
Before the locked local runtime loads its persisted development store, DeerFlow
repairs legacy assistant rows and version history so historical client metadata
cannot restore server privileges or be discarded by the runtime's startup
cleanup. Keep the backend dependencies synchronized with `uv sync`; this
compatibility path requires the declared LangGraph runtime versions and logs a
warning if the persisted-store contract no longer matches its expectations.
The documented command uses LangGraph's file-based custom-app loader, which is
also covered directly by DeerFlow's regression tests.

Standalone runs using `if_not_exists="create"` retain config and run metadata
on the newly created thread, including searchable tags; run metadata takes
precedence for duplicate keys. Thread ownership and MCP incarnation remain
server-owned, and later runs do not replace the thread's creation metadata.

For workflows that invoke `backend/langgraph.json` through LangGraph Studio or
a direct LangGraph Server, DeerFlow consumes the authenticated identity
published by that runtime and uses it for custom-agent configuration/SOUL, user
skills and skill policy, uploads, thread data, and memory reads/writes. This
keeps authenticated runs out of the shared `default` filesystem bucket, and the
server-owned identity takes precedence over ordinary client-supplied `user_id`
values. External identities such as email addresses are mapped to stable,
collision-resistant directory-safe user IDs before accessing DeerFlow storage.
The default DeerFlow service topology remains the Gateway-embedded runtime
described above.

Gateway runs automatically enforce native delivery for artifacts created or modified under `/mnt/user-data/outputs`: `present_files` must present at least one output produced by the current run, and the terminal `run.delivery` receipt must be durably recorded. Virtual artifact paths are resolved within the same authenticated user and thread scope that produced the output before the output-directory boundary is validated. Delivery scans have their own output-only budget, so scratch workspace files cannot hide a finished output. A truncated or failed output scan reports incomplete verification rather than success. Runs that do not produce output artifacts keep ordinary conversational behavior.

Thread-scoped `runs.wait()` calls that finish with `status: error` report the current run error instead of an earlier answer. The asynchronous Python LangGraph SDK raises by default; pass `raise_error=False` to inspect the returned status and error.

DeerFlow's built-in custom events are available through both LangGraph streaming interfaces: native clients can continue subscribing to `stream_mode="custom"`, while callback-based integrations can consume the same payloads as `on_custom_event` records from `astream_events(version="v2")`. The callback event name matches the payload's `type` field.

#### Docker Production Deployment

Clicking Stop cancels the active sandbox command, including statements after a long-running command. Docker/AIO keeps shell state between successful calls, replaces the shell after cancellation, and preserves background jobs started by earlier calls. The composer accepts the next message once the stopped worker has finished draining.

Local Linux sandboxes use bounded rescans to catch marked descendants that fork
while cancellation is scanning for detached children.

HartMesh release notes describe database schema changes relative to the previous
release, including upgrade behavior, or explicitly state that there are none.
See [CHANGELOG.md](CHANGELOG.md) and the
[HartMesh release procedure](RELEASING.md#hartmesh-distribution-releases).
New candidate image adoption also requires a successful GitHub Docker acceptance
run on the exact backend/frontend digests with both SQLite and PostgreSQL/Redis.
The release includes a separate acceptance record; the image manifest retains
schema 4. See the release procedure for evidence retention and retry steps.

Run `python3 scripts/docker_acceptance.py --artifacts /tmp/hartmesh-docker-acceptance`
to build the production Gateway and frontend images and exercise sign-in,
uploads, chat, file delivery, sharing, exports, errors and history through nginx in a disposable
Docker stack. It uses synthetic accounts and a scripted local model; Docker,
the existing frontend test dependencies, and Playwright Chromium are required.
Add `--stores postgres-redis` to use isolated PostgreSQL and Redis; supply both
`--backend-image repository@sha256:digest` and `--frontend-image repository@sha256:digest`
to exercise existing image bytes. Supplied images are preserved. Both store
modes run in pull-request CI. See the
[acceptance coverage and evidence](RELEASING.md#docker-acceptance).

Gateway `/health/ready` returns 503 when a required database, checkpointer or
streaming/login Redis backend is unreachable. Redis results are cached for one
second; `/health` remains liveness. Compose marks an unhealthy container but
does not restart it solely for that status; operators or their monitoring system
must act on the signal.

`./scripts/deploy.sh` supports building and starting separately:

```bash
# One-step (build + start)
./scripts/deploy.sh

# Two-step (build once, start later)
./scripts/deploy.sh build       # build all images
./scripts/deploy.sh start       # start pre-built images

# Stop
./scripts/deploy.sh down
```

### Advanced
#### Sandbox Mode

DeerFlow supports multiple sandbox execution modes:
- **Local Execution** (runs sandbox code directly on the host machine)
- **Docker Execution** (runs sandbox code in isolated Docker containers)
- **Docker Execution with Kubernetes** (runs sandbox code in Kubernetes pods via provisioner service)

In the Compose sandbox, a lost command response leaves the outcome unknown.
A command may already have written a file or changed an external service.
Check that file or service before repeating the command. A later authorized
operation can use files saved in the conversation workspace after its container
is replaced. For a synth, an interrupted run reports when HartMesh cannot
verify its resident sandbox. Resume through a new authorized run after the
Home becomes available.

Python library availability depends on the sandbox environment. The optional
`sandbox.python_libraries_profile: hartmesh` declares that an operator has
verified the eight imports asserted by `docker/sandbox/Dockerfile` in an explicit,
digest-pinned local AIO image. The shipped Compose profile sets this declaration;
the default is `null`. Local execution, remote provisioners and unverified images
receive generic dependency guidance. The declaration performs no runtime probe
or installation. Restart the Gateway after changing the image or profile so its
prompt and running provider use the same configuration.

For OpenSandbox or Tenki, add `opensandbox` or `tenki` to `UV_EXTRAS` in the
root `.env` for a source checkout or to the build argument for a custom
backend image. A nonempty list replaces the extras detected from
`config.yaml`. Include every extra you need. For example, a deployment
using PostgreSQL and Discord can set `UV_EXTRAS=postgres,discord,opensandbox`
or `UV_EXTRAS=postgres,discord,tenki`. Select the provider in `config.yaml`.
Installing an SDK leaves the storage requirements for managed synths unchanged.

The optional [Tenki provider](backend/packages/harness/deerflow/community/tenki/README.md)
retains failed termination handles for retry and rejects late acquisitions after
reset or shutdown. If shutdown reports outstanding work, retry after its SDK
workers finish or the remote service recovers.
At process exit, outstanding cleanup is logged without an exception traceback.
                                   
In Local Execution, `glob` and `grep` can search the skills root (default
`/mnt/skills`) across its mounted categories. Patterns stay relative to that
root, and one result limit covers all categories. User isolation, disabled-skill
filtering and read-only mounts still apply. Configured category mounts such as
`build` or `logs` remain searchable; ignore rules apply inside each mount. A broken
category mount stops the root search, and the Gateway warning log identifies its
virtual path.

Sandbox references in conversation state are server-owned. External run and
thread-state APIs reject caller-supplied `sandbox` values; when restoring a
checkpoint, the runtime resolves the reference against the authenticated user
and thread before a tool can reuse it. A missing runtime thread ID raises an
error even when the referenced sandbox is cached.

When host Bash is enabled for Local Execution, DeerFlow starts OS detection with `uname -s`, then uses `sw_vers` on Darwin. On Linux, it reads host system files such as `/etc/os-release` only when the active sandbox policy permits it. Host filesystem path checks still apply; after a blocked path, the agent is directed to use a permitted command-only probe or virtual path instead of repeating the rejected command.

For Docker development and production, service startup follows the configured
sandbox mode. With `AioSandboxProvider`, an omitted `provisioner_url`, an empty
string (`""` or `''`), or YAML null (`null`, `~`, or a blank value), including
trailing comments, selects `aio`: `provisioner` is not started and the Docker
socket overlay is enabled. This grants the gateway host root-equivalent Docker
access; see the [sandbox security notes](backend/docs/CONFIGURATION.md#sandbox-isolation-and-the-docker-socket-dood).
A nonempty URL selects provisioner mode without that overlay. Quoted `"null"`
and `"~"` are nonempty strings, not YAML nulls; mode detection does not validate
URLs. The default local provider never enables the socket overlay.

Local AIO sandbox port allocation stops at TCP port 65535. If the remaining
ports from the configured starting port are occupied, allocation reports
that no port is available instead of attempting an out-of-range bind.
In open network mode, a missing Docker/Apple Container CLI or a permission-denied
CLI startup returns the reserved port while reporting the original error, so
repeated attempts do not exhaust the port range. Restricted network creation
returns its reservation when no proxy could have been created or after confirming
that the proxy has been removed, including when later network cleanup fails.
An uncertain proxy keeps its reservation in the existing local cleanup ledger.
Later creation attempts do not automatically reclaim it. The reservation remains
until the existing ownership-fenced absent teardown completes or the backend
process restarts. This bookkeeping does not provide durable recovery across
backend instances.

AIO teardown failures retain a generation-bound cleanup record. Partial shutdown
reports failure and can be retried; retries verify the runtime identity and absence
before completing cleanup. Healthy replacements with the same logical ID remain
reusable, including after background recovery into the warm pool.

See the [Sandbox Configuration Guide](backend/docs/CONFIGURATION.md#sandbox) to configure your preferred mode. For absolute skills paths and custom directory mappings on Linux, macOS, Windows, WSL, or a Docker Gateway, see [Skills and sandbox paths](backend/docs/CONFIGURATION.md#skills-and-sandbox-paths).

Managed async AIO runs can opt into bounded sandbox prewarming to overlap startup
with the first model call. Direct SDK graphs keep lazy acquisition. It defaults off; see the guide and
[sandbox benchmarks](backend/scripts/benchmark/sandbox/README.md) before enabling it on a shared host.

Remote directory listings report traversal failures (for example, unreadable
directories) as incomplete results, even when no entries were returned. A
missing start path is reported separately as “Directory not found.”

The optional [Tenki cloud sandbox provider](backend/packages/harness/deerflow/community/tenki/README.md)
uses Tenki SDK 1.4.0 or newer. Timed-out commands preserve partial output and
report `Exit Code: 124`; unsuccessful health checks cannot reclaim a warm sandbox.
Health probes tolerate login-shell output around the `ok` line, and failures log
the sandbox ID and probe output before replacing the sandbox.

The optional OpenSandbox provider mirrors generated output files to local thread
storage at turn completion for Gateway previews and downloads; see its
[synchronization limits and failure behavior](backend/packages/harness/deerflow/community/opensandbox/README.md#lifecycle-and-contract).
An invalid UTF-8 filename is skipped without blocking other outputs, and
same-size content edits are still copied on release.
Outputs with case- or Unicode-equivalent file or directory names are skipped
before copying, and aliases of existing local paths are rejected, preserving
previous complete copies.

The [sandbox benchmark](backend/scripts/benchmark/sandbox/README.md#opensandbox)
also supports OpenSandbox cold acquisition, warm reuse and concurrent scopes,
using the configured service connection and reporting unconfirmed cleanup as a
failed run. Live runs require a disposable OpenSandbox service and runtime home.

BoxLite shutdown rejects late VM registration and keeps its SDK loop open while
in-flight acquisitions finish. If they cannot drain within five seconds,
shutdown fails with resources still owned and can be retried.

Successful `read_file` calls treat a JSON document's `error` field as file data,
not a failure of the read tool. This keeps receipts accurate when inspecting
saved API error responses and avoids blocking later reads when the optional
`tool_progress` guard is enabled. Actual read failures and output truncation
still retain their error or partial-result status.

#### MCP Server

Open **Settings → Connections** to sign in to an available service with your own
account. Use **Check**, **Reconnect**, or **Disconnect** to manage it. When a
connection needs reconnecting, its sheet opens on **Reconnect**. An unavailable
connection opens on **Done**. The same page shows which company connections are
working. Administrators can switch
services on, set up sign-in, and connect an account for the company. A company
connection can be used in everyone’s chats and in the synths whose owners
switch it on. **Details** on its row opens **Check** and **Disconnect**.
During company setup, the title and the Cancel and Save buttons stay in view as
the guide and fields scroll; with a very long title, they scroll too.

Where your provider has an app of its own at a vendor, nobody sets one up: an
administrator switches the service on, and people sign in with the vendor.
**Details** then holds the choice of an app of your own and, where the provider
tells them apart, whether private accounts may connect. A company that has its
own app keeps it until an administrator presses **Switch**. Everyone stays
connected and signs in again when it suits them.

In an ordinary chat, HartMesh can suggest connecting a service that would help
with your request. **Connect** opens personal sign-in and returns you to the
conversation. Ask again to use the connection. **Not now** dismisses that offer.

Administrators can open **Settings → Connections → Add by address** to enter a
remote MCP service’s HTTPS address and optional service-account token.
**Save and check** reports how many tools the service offers. A failed check
leaves the connection saved for editing. Use **Check** to try again, or
**Paste a JSON definition instead** for advanced configurations. Each entry shows
which host it points to. **Change setup** opens its fields, with **Remove this
connection** at the end. A question comes before an entry is switched off; its
setup stays saved.
Provider support links in workspace notices use the same touch and pointer
target sizes as other workspace controls.

Tool steps mark explicit execution failures. Scheduled-task steps show completed
operations only after a valid response, rather than when the request is issued.

The model's reasoning stays closed above its answer until you open it. One you
opened stays open until you close it or load the page again.

HartMesh's web client has no debug display of tokens. In the upstream web client
(`frontend/`), enable **Token Usage → Debug** to inspect generic/MCP tool calls.
Each **Tool details** panel starts collapsed and shows the tool name, call ID,
input, and received result or explicit error. Large previews are truncated;
fields whose names exceed the remaining preview budget are omitted rather than renamed.
Structured previews retain complete JSON syntax, including escaped strings and closing delimiters.
Array previews stop when the text budget cannot display another element; literal ellipsis values are preserved.
Consecutive generated markers at an array's end share one ellipsis indicating an omitted suffix; markers before later values retain their positions.
Text results retain their original representation, including large numeric IDs and duplicate JSON keys, without reparsing. Text exceeding the limit is shown as a prefix with a truncation notice; structured objects and arrays are formatted separately.
Copy actions copy only the displayed preview. This is a frontend view of data
already received by the browser, without an additional secret-redaction layer.

In plan mode, malformed TODO statuses return normal tool-validation errors without aborting token attribution, so the agent can correct the call.

Tool-produced paths and URLs can be retained as short artifact handles across context compaction (`tool_artifacts` in `config.yaml`). Handles distinguish separate tool-result occurrences, even when a provider reuses call IDs. Standard MCP image URLs are captured alongside file references, including results from stdio and HTTP servers. Detected file URLs preserve their query strings and fragments. Free-text sandbox paths retain spaces inside matching ASCII quotes, backticks, or curly quote pairs, including backslash-escaped wrappers. Unterminated spans and delimited values containing a line break or tab are skipped. Free-text artifact references retain balanced ASCII and CJK brackets in literal paths and URLs while trimming surrounding prose punctuation. When PII redaction is enabled, model-visible artifact labels follow that policy; internal references stay intact for tool argument resolution. The configured registry limit retains the newest artifacts, while checkpointed processing identities prevent evicted results from being recaptured after restart. Resolution runs before authorization and write-safety checks; unknown or expired handles return an error without executing the tool. Small unknown structured results may be retained as complete JSON up to 4096 UTF-8 bytes; empty or oversized payloads are skipped. Handles are agent-local: task arguments resolve parent handles to concrete references, and delegated reports must return concrete references rather than child-local handles. A truncated model projection reports how many handles are omitted.

DeerFlow supports configurable MCP servers and skills to extend its capabilities.

Customer administration is denied by default, including for administrators.
The deployment operator may delegate plugin management, owner-private skill
management, and local MCP management independently through `customer_administration`
in `config.yaml`, then restart the hosting runtime. Local MCP creation,
reconfiguration, and activation additionally need an exact launch definition in
`approved_local_mcp_definitions`; bundled capability names grant no approval.
Ordinary use of enabled tools and personal remote MCP connections remains available.
The UI reports effective operations, including ownership and host support.
In **Settings → Skills → Provided**, signed-in administrators can turn bundled
public skills on or off for everyone in the deployment. Members with access to
Skills can check each skill’s status. The operator manages bundled packages,
integration installation, and global cache reloads.
See [customer administration](backend/docs/CONFIGURATION.md#customer-administration).

When private skill management is delegated, authenticated owners can copy a
Provided skill, import an archive, edit their private packages, restore history,
and change their own enabled state. Copies default to a distinct private name
and show their source. Reusing a provided name requires explicit consent; an
existing private package still returns a conflict. Provider disable settings
continue to limit private copies. Disabling management preserves owner reads,
history and exports. Personal access tokens cannot manage private skills.

Operators can publish stable read-only skill baselines from an existing source
folder with the preinstalled backend environment:

```bash
backend/.venv/bin/python scripts/provider_skill_pack.py /path/to/skills office
# Explicitly upgrade the same pack:
backend/.venv/bin/python scripts/provider_skill_pack.py /path/to/skills office --replace
```

The pack is stored under `DEER_FLOW_HOME/integrations/skills/provider/office`.
Its names must be unique across provider packs. Explicitly promoted packs take
precedence over the legacy global-custom fallback and survive private installs;
upgrades preserve private content, histories and owner switches. Replacement
requires Linux atomic directory exchange; unsupported hosts leave the old pack
unchanged. Restart the
Gateway after promotion or upgrade to refresh every worker's catalog.

A new synth conversation can open before its first reply without waiting for
its tools to finish loading.

While signed in, you can leave a synth’s Files tab during an upload and return to its original folder to see the result. If the connection drops, HartMesh checks the original operation and shows the filename the Home saved. Changing accounts or losing access clears the transfer from view.

A connected service supplies separate tools for your own account and the company's account. Custom agents can select a specific connection. A synth can use a company connection only when its owner has switched it on for that synth. Reconnecting the account keeps that switch. Disconnecting it ends the synth's grant. Where two services share one sign-in at the company that runs them, disconnecting one here leaves the other in place. The note on **Disconnect** says what removing access there ends. If an administrator loses access while the service is checking a replacement company key or completing sign-in, the company keeps its existing connection.

Personal chats, custom agents and schedules use their configured MCP connections. When company connections are enabled, a synth’s owner can switch selected company connections on under **Settings**. Everyone with access sees the connection names. The owner also sees who switched each one on and, for a connection added by address, its host. A synth uses the configured company account. If the service requires confirmation, only that message’s sender can respond. Other participants see a short status until the question closes. A person who uses the synth can ask it to send information it can read to the connected service. Each person can also switch their own services on under **Settings → Your connections**. A synth uses those accounts only when replying to that person’s message. Helpers, packages and assignments have no personal connections. Open the conversation on the web to see whose account each action used.

Inline MCP audio results are not supported. Stdio tools report an explicit error, matching HTTP/SSE tools, rather than treating base64 audio as a successful text result.
When durable MCP background tasks are enabled, agents can use `list_background_tasks(status="failed")` or `status="input_required"` to find failed tasks or tasks awaiting input in the current chat. Other supported statuses are `submitted`, `working`, `completed`, and `cancelled`; omitting the status preserves existing behavior. The database applies the filter before limiting results to the 20 most recent matching tasks. When combined with `active_only=true`, both filters apply: active statuses are `submitted`, `working`, and `input_required`, so terminal statuses return an empty list. `GET /api/threads/{thread_id}/mcp-tasks` supports the same `status` and `active_only` filters before its `limit` (default 50, range 1–100); for example, `?status=failed&limit=20`. Unknown statuses return 422, and omitting the filters preserves the existing response.
For HTTP/SSE MCP servers, OAuth token flows are supported (`client_credentials`, `refresh_token`).
On deployments whose connections are written by tenants (`DEER_FLOW_TENANT_WRITTEN_ENDPOINTS=on` in the Gateway's environment, which the Compose bundle in `deploy/compose/` sets), MCP connections are sent as typed, without `$NAME` substitution, and MCP connections, their OAuth token endpoints and custom OpenAI-compatible model endpoints may only use public HTTP(S) addresses. A provider can allow named private endpoints as exact `host:port` pairs in `DEER_FLOW_PRIVATE_ENDPOINTS`. Deployments that do not set the value are unchanged. See [tenant-written deployments](backend/docs/MCP_SERVER.md#deployments-whose-connections-are-written-by-tenants).
Missing, malformed, or out-of-range token response `expires_in` values use a one-hour default lifetime. This includes lifetimes that cannot be added to the current time without overflowing the expiry timestamp.
Durable HTTP/SSE task status and cancellation calls select configured `user_auth` credentials using the persisted task owner, including after restart; per-request secrets are not retained for background calls. If a request-scoped credential overrides submit authentication, both credentials must authorize access to the same remote task.
For stdio MCP servers, per-tool call timeouts can be configured with `tool_call_timeout`; durable background-task calls honor the same setting for HTTP/SSE servers as well.
Durable background-task status and cancellation calls renew their claims while they run, so a slow response can still be saved after the original lease duration. If ownership is lost or renewal cannot be confirmed, the worker stops its local call and leaves recovery to the durable state. See [control-call leases](backend/docs/mcp-control-leases.md) for recovery and shutdown behavior.
The persistent stdio session pool evicts only idle sessions at capacity. If every pooled session is executing a tool, a new session request fails with a capacity error and can be retried after a call finishes.
For stdio file outputs, a bare filename is linked to a uniquely matching file created or changed by that call. Filenames embedded in unrelated paths, including Windows backslash paths, are left intact. Explicit remote URLs (`scheme://...`) retain their original query parameters and fragments even when these contain a generated file's name or path, including URLs with backslash-escaped quotes or markup delimiters; local references outside the URL still translate normally.
For HTTP/SSE background-task calls, `session_init_timeout` separately bounds connection setup (including the SSE endpoint event) and MCP initialization together; it stops applying once the tool call begins. Initialization deadline errors identify the server and configured time limit.
Ordinary `task` subagents retain the parent run's captured thread incarnation for MCP calls, including legacy threads, so delegation preserves the same lifecycle scope.
MCP tool names are prefixed with `<server_name>_` by default to prevent collisions across servers. If a server already namespaces its own tools, set `tool_name_prefix: false` on that server in `extensions_config.json` to keep the original names. Disable the prefix only when the resulting names remain unique across all enabled servers.
The Gateway's owner-scoped preferences API persists notification, default model,
conversation mode and reasoning-effort values supplied by API clients; account
export includes those saved values. HartMesh's current settings UI keeps these
choices and thread-specific model overrides in browser storage. It does not
synchronize them between browsers or upload existing local choices. Browser
notification permission must also be granted on each device.

In a new chat, the submitted question stays above its streamed reasoning and
tool steps while the server creates the conversation and confirms the message.

While a chat runs, choose **Queue** in **Send while working** to send a follow-up
with text, files, or both. Follow-ups run in order. Each waits for the previous
run to finish successfully and receives only the files selected for that
message, even when two messages use the same filename. Pending messages and
their filenames appear above the composer. You can remove a message while it
waits. In a synth conversation, the person who started the current chat turn
can queue a follow-up. Its files go to that conversation’s working folder.
Scheduled runs, tasks of synths and other autonomous runs keep their usual wait.

In an ordinary chat, choose **Steer** to send a text update to the current
task. Active tool calls finish first, and native subagents pause at a safe
boundary while the main agent handles the update. If an update arrives before
the agent's next actions run, the agent plans again with it. If the agent then
asks a question or shows a card, running subagents stop. Their results so far
appear above the question, and updates the model has not read are marked as
not applied. **Stop current task** keeps the Goal. Explicitly replacing the
work can clear it.

These controls require a Gateway that stores run inputs. If the connection
drops during submission, retry the retained draft to reconcile the original
request. If the Gateway confirms that the run finished before it accepted
the draft, you can submit it during the next run. With database persistence,
unapplied messages survive a Gateway restart. Use **Send again** to request
delivery after the run ends. The Gateway rechecks access and storage limits.
The open chat follows the resulting run even if you sent the message from
another tab. Opening a chat later never replays a completed run.

Markdown and JSON conversation exports from the chat header or sidebar read all
persisted history pages, including earlier turns outside the loaded view or
compacted model context. A failed history read stops the export instead of
downloading a partial transcript. Public demos export their bundled messages.

Capability Center groups plugins by office collaboration, documents and knowledge, search and research, business and data, and development and operations. The directory includes setup references alongside existing MCP configurations and Lark. Recommended integrations and built-in support do not imply an installed or verified connection; the Installed filter shows configured MCP entries and installed Lark only.

Personal MCP connections configured in the web interface are persisted per user.
Use `cn models` to review the running order and [preview changes to shared and customer model lists](deploy/compose/README.md#operator-managed-models) before restarting.
The running report also shows the current web search selection and any search problems.

The [company model key store](deploy/compose/README.md#preparing-the-company-model-key-store-on-upgrade)
lets administrators check and save credentials through a session-only API.
Prepare the wrapping secret before upgrading. The operator command also
shows which company keys are present. A company key answers for the models
chosen from it: a model already in the list is still listed once and is asked
through its keys in turn, and any other model is added after the list.
Administrators can [switch a model off and choose the default](deploy/compose/README.md#switching-models-off-and-choosing-the-default)
without a restart. Use AI models to pick a replacement default or manage
the last available model.
An administrator can inspect model availability and recent usage at
`GET /api/ai-models`. The response identifies current routing problems and
any substitutes. If a provider changes its endpoint, enter a replacement
key to use the new destination. HartMesh never forwards a stored key there.
Administrators can review interruptions in **Settings → AI models** and
check whether access has returned. Chat links to these settings when an
administrator can help. Closing an alert hides it in that browser for the
current account. A later interruption can show another alert.
When a saved model is unavailable, conversations use an allowed fallback. Run events identify the substitute for each reply.
At the first start with the wrapping secret, the model and search keys saved
under Provider keys and the saved models (`/api/managed-models`)
[move into the store](deploy/compose/README.md#keys-and-models-an-earlier-release-saved).
Search terms go to the web search service administrators choose, and some
services also receive the addresses of pages to read. A new choice applies
from the next search. `cn models` lists each key and saved model
the move leaves, with why. Back up the data disk before upgrading: a
downgrade restores that backup.

Operators can inspect [model provider descriptions](deploy/compose/README.md#model-provider-catalogue) with `cn pack`. Adding a description does not change which models answer.
The report identifies incompatible model options before an administrator adds credentials. Provider files can suppress unsupported sampling controls, preserve Gemini tool identifiers and configure reasoning levels for Claude or Gemini.
The same command lists [web search descriptions](deploy/compose/README.md#search-catalogue) and flags invalid files.

Install the [connection catalogue](deploy/compose/README.md#connections-by-sign-in) in `operator/product/connections/` together with the matching release. Restore both together on rollback.
A pack can also offer [the provider's own app at a vendor](deploy/compose/README.md#the-providers-apps); `cn pack` says what an installation still needs for it.

The [search catalogue](deploy/compose/README.md#search-catalogue) describes the nine search integrations shipped in the Compose bundle. Reading a description runs no search and sends no key.

Without an installed service pack, Connections has no listed services. **Add by address** still works. Operators can check the current pack or a candidate with `cn pack`. For catalogue services, an operator can inspect the installation with
`python -m app.connections.cli status` or list the services with
`python -m app.connections.cli services` from the Gateway's backend directory.
The commands report the HTTPS return address, service switches and client setup.
Services start switched off. A release with no verified entries offers none to users.
The `set-client` command accepts the client secret on standard input.

When a service is enabled and its client is ready, sign in at the service
in the same browser session that started the connection. The browser returns
to the workspace, where the Gateway reports whether the connection succeeded.
Reconnecting updates the saved connection and keeps its existing assignments.
Disconnecting removes access from HartMesh even if the service is unreachable.

Adding, changing or toggling a connection by address now requires an administrator,
including personal capability installations. Members can still use addresses they
saved under ordinary-user policy and remove their own through the personal MCP API.

Personal MCP HTTP/SSE connections admitted under the public-network policy load TLS trust off the Gateway event loop, while retaining public-address checks, certificate verification and per-origin connection isolation.
Unexpected failures when changing deployment or personal MCP configuration return fixed error messages; exception details stay in server logs.
Deployment tools remain shared. Administrators can add, edit, enable, disable and delete shared MCP servers under **Platform provided**; ordinary users see their status without controls. An administrator can check a saved, enabled HTTP or SSE connection to see how many tools it currently offers. The check has a 20-second limit and uses the deployment’s usual address restrictions. Personal plugin switches affect only the signed-in user's connections. See [connection ownership](docs/capability-center.md#personal-and-deployment-mcp-configuration).

For plugin manifests, adapter registration, and Agent capability selection, see
[Capability Center integration contract](docs/capability-center.md).

DingTalk and WeCom group notifications and HubSpot CRM are bundled configurable
plugins. Administrators supply robot credentials or a HubSpot private app token;
Agents can then send requested group notifications, list companies, or create
contacts. Saving configuration performs no external write. These plugins reuse
the existing MCP lifecycle and require no separate plugin service. See the
integration contract above for required fields, scopes, and feature boundaries.

Plugin brand icons are bundled locally. When adding or editing one personal MCP plugin, users can upload a PNG, JPG, or WebP image (up to 2 MB), preview it, or restore the default icon. Changes take effect only after Save; custom icons persist across browsers as a normalized 128px PNG in the server entry's display-only `presentation.icon` metadata. They are not sent to the MCP transport.

Capability Center > Plugins adds, replaces, and deletes one MCP server at a time through targeted mutations that preserve concurrent sibling changes; deletes use a bodyless URL-addressed request. An invalid stdio command on one server no longer blocks toggling another, while enabling that invalid server remains protected by the command allowlist and surfaces the backend validation message in the UI.
Targeted updates accept both DeerFlow's `type` field and the MCP-spec `transport` field for SSE/HTTP servers.
Runtime MCP and skill updates replace `extensions_config.json` atomically, so an interrupted write cannot leave the shared configuration truncated or partially written. Every Gateway worker or instance that reads the same file picks up a new revision on its next read (the cache checks the file's content signature), so MCP and skill changes made through one replica apply to the others without a restart; a missing, truncated, or invalid revision keeps the previous configuration until a complete one lands, including when the file disappears during a reload.
The admin MCP cache reset advances a durable generation marker in the writable config directory. Every Gateway worker mounting that same directory retires its own cached tools and pooled sessions before the next lookup; replicas with independent filesystems are not implicitly covered. If no config path is available, the API reports a process-local reset instead.
The parsed extensions configuration and its recorded content digest come from the same read, so a racing edit followed by a timestamp-preserving backup restore cannot leave a different revision cached indefinitely.
Changes to the global `mcpInterceptors` chain rebuild every server's tool wrappers,
including when a server configuration is edited at the same time.

`extensions_config.json` accepts UTF-8 with or without a leading byte-order mark (BOM), including files saved as UTF-8 with BOM by an editor.

When deferred MCP tool discovery is enabled, `tool_search` supports opt-in literal keyword queries such as `keywords:notebook jupyter`. Keywords match names and descriptions in any order, ranked by distinct term coverage and then name hits; ties retain catalog order. This mode uses the first 256 characters after the prefix and at most 16 unique whitespace-separated terms, returning up to five tools. Punctuation stays literal. Bare queries and `+required` ranking keep their existing regular-expression semantics; `select:tool_a,tool_b` still fetches all exact, case-sensitive name matches.

MCP routing metadata describes tool capabilities as advisory context. Matching a keyword in user text does not reveal a deferred schema or establish that the user requested a tool. The agent selects appropriate tools via `tool_search`; the legacy `auto_promote_top_k` configuration is accepted but does not trigger automatic promotion.

Deferred MCP schema selections last for the current user turn. They remain active across that turn's model/tool loop and checkpoint resume, then become deferred again when a new user message starts the next turn. Legacy in-flight checkpoints retain previously searched tools in their original scope.

Deferred `tool_search` regex queries share a 100 ms execution budget across the catalog, including `+required` ranking. Patterns are limited to 256 characters and searchable names/descriptions to 65,536 characters each. Queries that exceed a limit return a retry hint without promoting partial results; use a simpler pattern, `keywords:`, or `select:` with exact names. Oversized catalog fields are reported with the tool name, field and length, and logged with the MCP server name when available; use `keywords:` or `select:` because simplifying the pattern cannot shrink a catalog field. Exact selection remains uncapped and bypasses regex limits; the literal `keywords:` mode also bypasses regex limits. Invalid regex syntax still falls back to a literal substring match.

OpenViking users can register the official Streamable HTTP endpoint at `/mcp`
with an owner-bound USER API key. The native `forget` tool is exposed for
capability parity; deletion is irreversible, so it should be called only after
explicit user confirmation. DeerFlow does not enforce that confirmation. This
explicit, model-selected MCP tool path can run alongside the separate automatic
OpenViking memory backend; it does not replace automatic turn capture or recall. See the
[OpenViking MCP tools configuration](backend/docs/MCP_SERVER.md#openviking-mcp-tools).

The Gateway can adapt an MCP server's ordinary `submit` / `status` / `cancel` tools into durable background tasks. The Agent sees only the configured submit tool and a DeerFlow-local task ID; remote IDs are persisted before the submit call returns, while status and cancel stay internal to the runtime. Polling uses cross-worker leases, exponential retry backoff, scoped MCP sessions, bounded result storage, and restart recovery. A status-tool `isError` is retained as a bounded diagnostic and retried; servers report a permanent remote-task outcome through a normal structured result with `status: "failed"`. Remote poll hints are finite positive numbers capped at 24 hours, artifact-reference JSON is limited to 64 KiB, and task/server identifiers are validated against their durable SQL column limits before persistence. Input-required and terminal updates wake the current chat through idempotent Agent runs, while `list_background_tasks` and `cancel_background_task` let the Agent manage tasks without asking users for remote handles. Current-thread tasks are available through `GET /api/threads/{thread_id}/mcp-tasks`, its detail endpoint, and `POST /api/threads/{thread_id}/mcp-tasks/{task_id}/cancel`; when the task runtime actually starts, the Web UI exposes the same safe local view from the chat header with live status refresh, cancellation, and on-demand result, artifact, input-request, status-error, and cancellation-retry details. Default-disabled and memory-backend deployments hide that UI and do not poll the task endpoints. A failed remote cancellation remains queued with backoff, and its latest bounded error and attempt count stay visible in the expanded task card. Enable `mcp_tasks` in `config.yaml`, configure `task_toolsets` with exact raw tool names in `extensions_config.json`, and use a SQL database backend (`sqlite` or `postgres`). Task-enabled server connection, authentication, interceptor, timeout, or binding changes require a Gateway restart so Agent tool discovery and background calls cannot use different configuration versions. `input_required` is notification-only for now: DeerFlow can display the request but cannot yet submit the user's answer back to the remote task.

For deployment-level HTTP/SSE servers with `task_toolsets`, discovery, ordinary
tools, and background task calls share OAuth token state within one Gateway
process, including across tool-cache resets. Rotated refresh tokens stay in
memory; they are not written back to configuration or shared across processes.
After a restart, the configured refresh token must still be valid.

Notification launch and failed Agent-run deliveries use capped exponential backoff with a visible attempt count and stop after five failed attempts. When a bounded ordinary release exceeds its drain deadline, the service retains ownership until it settles. A permanently rejected target such as a deleted chat is dead-lettered immediately instead of retried forever or recreated. Cancellation endpoints return after durably recording the request; the background service owns the potentially slow remote MCP call and its retry schedule.

Notification runs keep their trusted delivery instruction separate from the framed, untrusted remote event payload. The process-started task runtime—not a hot config read—controls whether the task-management tools are exposed, so changing `mcp_tasks` requires a Gateway restart. `list_background_tasks` and `cancel_background_task` are ordinary business tools governed by the agent's own authorization, like every other tool.
See the [MCP Server Guide](backend/docs/MCP_SERVER.md) for detailed instructions.

Security: pass per-request MCP credentials only through `config.context.secrets`;
credentials must never be placed in either run metadata surface
(`metadata.auth_token` or `config.metadata.auth_token`). See [MCP credential migration and cleanup](backend/docs/MCP_SERVER.md#migrating-legacy-mcp-credentials)
for the supported interceptor flow and the required rotation and retained-copy
cleanup when migrating from legacy metadata credentials.

#### IM Channels

Settings keeps linked accounts available for disconnection during an app list outage.
Configured shared apps connect in the background and recover automatically after network
interruptions. If Slack rejects a token, check the keys before saving again. An unreachable
Slack service leaves the previously saved credentials in place.

An administrator can pause a shared chat app across the installation.
This closes its connections and expires outstanding pairing codes. Resuming
uses the saved credentials and existing accounts. To revoke those accounts
permanently, remove the app credentials. A Telegram pause applies to all bots
and preserves each synth owner's choice.

Open **Settings → Channels** and choose an app to link or disconnect your
own accounts. Copy the message into a direct chat with the bot. Keep the
browser tab so you can return to the same code. Use only a code you made
yourself. A disconnect leaves your earlier conversations in Chats.

Administrators see every chat app under **Apps for the company**, Telegram
first, and switch each one on or off for everybody. Switching an app off asks
first and keeps its keys, accounts and chats. **Change setup** holds the keys;
removing them there disconnects everyone. Removing an app from the operator's
list instead preserves the settings and connections.
Upgrade all Gateways together
and refresh Settings before managing channels. See the
[connection and upgrade guide](backend/docs/IM_CHANNEL_CONNECTIONS.md#connect-flow).

##### Telegram bots

Settings keeps the Telegram label and bot status while it checks for other
channels. If that check fails and another account is connected, open
**Channels** and choose **Try again** to refresh the list.

The last step of the setup leads to the bot with **Open the chat**. Where
Telegram is off for one of your synths by your own choice, **Change it** leads there.
Closing a completed Telegram setup focuses **Open** on the bot’s row
when it has replaced the setup button. Renewing an expired link focuses
**Open the chat** in setup or under the bot’s row. If renewal fails there,
focus stays on **Get a new link** so you can retry.

When Telegram is ready, **Connect Telegram** opens a step-by-step setup. The
current bot and step are restored when you return from the Telegram app. If
your company has not set up Telegram and you have no bots, Settings explains
what to do. The first successful connection records the local Docker engine when its ID is available. An unused
template can start on a new engine. An installation with current or previous
bot connections keeps its host protection. See the [Compose operator guide](deploy/compose/README.md#a-copy-of-a-deployment).

Synth pages offer Connect Telegram, Open in Telegram, or
Telegram settings according to the current bot state. The header explains
current access, policy and execution availability. A paused agent or busy files
alone does not prevent connecting. Rename and delete dialogs explain the effects
on connected bots; a new conversation offers the same connection flow.

Settings lists the ordinary chat, synths and custom agents, with
inaccessible owned bots retained at the end. Discovery waits for complete lists
and current access before opening setup. Setup explains shared readers and
protected delivery, retires late replies after access changes, and offers the
first currently connectable next target. Deletion notices remain visible until
Settings closes. Agent avatars share Telegram bot initials and colors.

In a synth chat, starting a new conversation keeps the synth’s
memory, files and tasks. After **Confirm** or **Confirm and resume**, the
decision receipt shows what you chose and when you decided, in your Telegram
settings timezone. A due time on a saved task always includes its day.
Telegram names the provider only for administrators. A protected availability
notice reveals the task after
you tap **Show**. Starting it requires a separate press.

Every synth has a Telegram setting. Its owner can allow Telegram, prevent forwarding
and saving, or turn it off after confirming the connected-bot count; the people it is
shared with read the setting, and a synth without an owner keeps it. It remains
editable during an execution hold.

The ordinary bot offers `/synths`, which lists at most twenty synths: those the person
owns first, then those shared with them. Names link to the person’s bot or its Telegram
settings row. Waiting counts include only questions the person can answer, which are
those of the synths they own. Queued lists recheck access before delivery,
and obsolete lists retire without delaying later replies. `/work`, `/task` and
`/status` point to those chats. Starting a task requires a separate action.
Every bot receives the updated command menu at the next start.

The first message and `/privacy` say who reads the conversation. On a shared synth they
also say what it remembers and who can see that; a private synth says that nobody but
its owner can use it. A person a synth is no longer shared with reads only that the
synth is not available to them, and their chat works again when it is shared again.

Account-policy checks and run configuration preparation keep file reads off the
Gateway event loop so Telegram admission can continue serving other requests.
When the Gateway stops, it waits for Telegram bot-link and delivery-queue
writes to commit or roll back and return their database connections.

Connected synths can message you when a question,
result or problem needs your attention. The owner replies to questions, reviews complete
results and files, decides, accepts results and requests changes. Decisions and acceptance require explicit confirmation;
answering a question never starts or resumes a task. Type `/work` (or
`/status`) to list tasks and open their details. Detail cards offer Start,
Resume and Stop when your current access allows them. Use `/task` followed by
your instructions, or answer its prompt with text or voice, to review a private
draft before saving or starting it. A result's suggested next step, including
on a reviewer’s result card, offers
Make this a task: review and edit its private draft, then explicitly Save
or Start it. This works for everyone who has access to the synth, whoever owns it
now, as long as the result on the card is still current: once the result has been
accepted, the press tells everyone that nothing is waiting on it. Without access,
the press says the synth is not available. When your account lacks the permission to
start, change or withdraw, the reply says so; when it lacks the permission to answer,
decide, accept, ask for changes or stop, the reply says the account does not have
the permission and to ask an administrator. Neither names the owner. Change and Withdraw open their own previews;
an Edit prompt also accepts a voice note and shows its transcript with the revised
draft. Saving an edit or confirming withdrawal is a separate gesture. Stopping targets the selected attempt;
a newer attempt cannot inherit an earlier cancellation request. An acknowledgement
of the request is separate from confirmed settlement.
Discarding a spoken task answer replaces the transcript and buttons with
a confirmation in your language. The task question stays open.
Late text and voice replies to closed task or Edit prompts stay held until
you choose Reopen, Send as new message or Discard. Reopen shows the current full
preview and asks for a fresh answer; it does not submit the held words.
Status messages offer Stop for their own active attempt. A task you stopped
offers Resume beneath its complete current preview; ended attempts lose Stop.
Eligible task news also offers Start or Resume beneath the complete current
objective and success criteria. The button becomes usable after every preview
part is delivered, and retains its original event through restart.
If a task changes before you press Start, the bot shows its complete
current preview and asks for a new Start press. An older button without a saved
task version also refreshes the preview before it can start work.
Start runs the task in its own conversation. If the synth changes during
admission, Start can make one bounded recovery while preserving the task you
approved. An uncertain launch retains its original operation; Cancel fences its recovery
too. A Start saved before the upgrade is not sent: the chat says so, and you start again.
Eligible saved answers, decisions and requests for changes also offer Resume
beneath the current preview. The owner can open Change after a cannot-help reply
or an attempt that ended without a result; saving the edit remains a separate press.
When an answer and running tasks are active, `/stop` offers The answer,
a task, or Everything. With only tasks, choose one or Everything
when several can be stopped. Choices retain their original targets through
restart; a later answer or attempt cannot inherit them. Expired choices require
a new gesture, while an uncertain cancellation keeps its original receipt.
Ordinary messages continue into the conversation when no task prompt is waiting.
A handover can produce a proposed task card. Start now, Save for later and Edit remain explicit
choices; Just answer continues in the same conversation. The proposal itself
saves no task and starts no work.
Agent-bot menus put `/work` and `/task` first; `/status` remains a typed alias.
Existing connected bots receive the updated menu at their next start.

Capacity counts include every occupied place. Running task details require
access to the corresponding synth. Missing start dates
or requesters stay unknown.
When a Start is waiting for a place, the bot offers a fresh Start button when
capacity becomes available. This service message arrives even with proactive
notifications disabled. Work still waits for the person's press.

A task proposal retained in a Telegram conversation appears as a read-only
card when opened in the browser. It shows the objective, success criteria and
any mentioned deadline, with a link to Work. Confirmation belongs to the original
Telegram card; displaying the proposal saves and starts nothing.
An active goal waits for the person's choice when a supported client presents a
proposal; proposing a task does not complete the goal.
Proposal preparation binds the card to its original message and run. An unreadable
or conflicting source stays held; it cannot create another draft or silently save Work.
The backend's task-control services retain a confirmed save and its original
Start request through restart. Uncertain starts keep their original identity;
cancelling a pending request does not claim that a committed start was undone.
Recovery replies qualify the original confirmed card and its saved child operation.
Read-only status stays available when Work is disabled; fresh starts still require
current permission and a complete confirmed preview.
The same services support explicit combined decision or spoken-answer confirmations:
the saved answer or decision keeps its own receipt and delivery, while Resume
retains one original activation request. Ordinary answers keep saving without starting.
Managed agent bots offer these combined confirmations where current access permits.
If saving succeeds but Start cannot be admitted, the save remains confirmed and
the bot explains the access, task settings or availability issue.
Restoring access does not restart that old request; starting later requires a
fresh current preview and press. Saved decision and spoken-answer requests that
expire show the current task separately, explaining that the original
Start window ended; starting again creates a new request.
Spoken task prompts reuse the private draft flow, preserving the original
prompt and displaying the heard text before the complete review card and its controls.

![Task proposal in a synthetic conversation](docs/images/assignment-proposal.png)

Notifications follow current access and the synth's Telegram policy. A question goes
to the synth's owner, in the chat, the morning summary and the count of waiting items. Protected
notifications reveal their details only after Show, and their files remain
protected. Digests combine related notices, progress messages follow the current
attempt, and optional morning summaries show completed work and items waiting
for you. Summary Start and Resume buttons and saved-answer reminders open the
current task preview; starting still takes a separate press there. A summary
with omitted waiting items opens the first native Work-list page. A summary with
nothing to report sends no message.

In Channels settings or a bot's `/settings`, choose which unsolicited messages
arrive, quiet hours and morning summaries. These preferences apply to all your
bots; quiet hours make messages silent, with the recent-chat exception, rather
than holding them back. A morning summary whose time falls in the
quiet hours is sent when they end. Replies to your own messages still arrive. Mute an
individual chat in Telegram to silence that bot.

Saved answers, files, albums and review notes retain their original operation
across interruptions. Changed or closed questions offer explicit recovery
choices instead of submitting old text to another question. Delivery Retry
rechecks the original source and current access; acknowledged files are retained
when a card needs replacement. The first notification-enabled startup establishes
a baseline without announcing old questions or results. Later restarts preserve
unread events and pending delivery. The first summary can include questions
that still need you, subject to your preferences and current access.

Site-permission cards of a synth go to its owner, checked when planned, sent
and answered. Another owner keeps an unsent card from appearing and prevents
its buttons from submitting another answer; the person is directed to the owner.
Cards still come only from a verified pending network request.
When a site is blocked without a card, the completed reply is followed by notices
for at most three distinct sites. Each notice explains how the recipient can ask
for access; it grants no permission and creates no action record.
If the turn ends with a question or permission card, its files and controls arrive
first. Answering that question does not cancel an earlier blocked-site notice.

A synth's Telegram policy is stored through the browser-session API by its owner.
The browser-session API accepts a synth's bots after current
access, policy and execution readiness checks, before validating
the token. It rechecks access and policy in the atomic writer. The host publication
path checks the
connecting person's current access and original instance conversation binding,
and carries their stored time zone into the request. Its direct file-write
boundary checks current chat access and attributes writes to the connecting
person without starting a sandbox. The file journal preserves operation IDs
across bounded transient retries and records explicit Send again presses separately.
Completed receipts provide the pending-attachment and model-composer handoff,
checking their original Home before reuse.
File messages sent while the target is paused or retired receive a file-specific
reply. Unavailable execution closes the message without downloading its files
or starting a conversation; withdrawn chat access takes precedence.
After a restart, saved files keep their completion receipts and interrupted file
writes offer an explicit retry. Recovery does not download or write them again.
The instance file-export boundary requires the recipient's current access. It reads the original Home directly, without
requiring a running sandbox. Saved output plans reserve each unknown-size
file's maximum before reading; albums split to fit the configured memory budget.
The sender holds that reservation through export and Telegram delivery, rechecking
file access and content protection after limiter waits. A person without access
receives the text answer and a plain file-access explanation. Only Space
contention retries automatically; other failures offer the appropriate saved
notice or explicit Send again control. If the synth's files are still being
changed after those retries, the notice says so and asks you to open the file on
the web in a few minutes.
The chat names the synth, explains who can read
the conversation, and offers web links according to the person's access.
The stored policy also governs existing instance links: protected messages
carry Telegram's content protection, and switching Telegram off stops polling.
Restoring it discards messages accumulated while it was off.
Synth bot links survive lost access, a pause, and temporary
service failure. A confirmed deletion removes each link and leaves an owner-only
unseen notice in Telegram settings (subject to event retention). Renames refresh each bot's public
name and picture. Instance run failures distinguish capacity waits from restart,
file-maintenance and startup failures. Full-files replies offer file navigation
to readers based on their current access. Before a run starts,
unavailable execution keeps the message for an explicit retry; a conversation
limit waits for up to two minutes and can be cancelled. Messages still waiting
when access is withdrawn or the synth is paused are closed
without starting a run; restoring access does not resend them. A busy response from
the run service rechecks that same conversation and instance before selecting
a wait or a manual-retry reply. When the Gateway confirms that a synth’s sandbox
is starting, the chat shows a preparation notice. If preparation continues
for 30 seconds, the notice changes. A second
consecutive startup failure adds guidance on whom to ask for help. Interrupted
answers explain an owner’s restart or a provider’s file repair from the original
run's structured error. Repair replies offer Files to readers with access,
and keep the original message for an explicit retry. Provider names use the public
product identity; native diagnostic text is never included.

Each person can connect a Telegram bot of their own to the ordinary chat, their
custom agents, and the synths they own or are shared with them. A bot answers only that person, and its conversations are
ordinary conversations that also appear on the web. The Compose bundle offers this
unless `HARTMESH_TELEGRAM=off`. Its [README](deploy/compose/README.md#telegram-bots)
covers the keys, the secret that protects bot tokens, the operator's commands, the log
and what is kept.

Bots are managed under **Settings → Telegram**, which lists the ordinary
chat, the person's synths, and custom agents. **Connect** walks through BotFather, the token
and pressing Start; **Change setup** shows a bot's address and last message, takes a new
token or another Telegram account, and removes the bot; a card on the new-chat page and
a button on a custom agent's card lead to the same place. A link a bot sends can be
opened signed out: after sign-in the person lands on the page it named. The
`/api/telegram-bots` routes need a signed-in browser session, so neither a personal
access token nor the internal token reaches them, and no response carries a bot token.

When the assistant's Telegram bot tells you a scheduled task did not finish
or was paused, its message links to the task when the installation has a
public address. A due time uses your Telegram chat's time zone.

**Messages.** Answers appear as temporary drafts by default, or as edited messages when
`telegram_bots.streaming` is `edit`. In edit mode, a background recovery check leaves
the visible preview for the live turn to finish. While an answer runs, further messages wait without
occupying a model worker and are answered together in order. `/stop` and the current
answer's Stop control stop that turn and discard its waiting messages. When all slots
are busy, a message waits for up to two minutes. Cancel takes it out of line
and Try again makes a new attempt. A table too wide for a phone arrives as
labelled lines. An answer a chat cannot carry, such as one holding text shaped like a
bot token, says so after two minutes and links to the conversation on the web, so that
one answer never stops the chat. When the AI service refuses the account, for example
out of quota, the chat says so and whom to ask. A deleted custom agent's bot says so,
with a link to Telegram settings. Neither a redelivered update nor recovery after a
restart runs the model again: a reply that was saved is sent, and only the parts not
yet acknowledged.

**Commands and skills.** `/help`, `/privacy`, `/web`, `/settings` for the language, and
`/new` with Start new / Keep this one. A message that begins with `/` and names one of
the person's skills runs that skill. It stands alone: it joins no earlier text and does
not answer an open question. A skill that is off, or that a custom agent does not use,
gets a plain answer instead.

**Questions.** Bots present clarification choices, typed alternatives and forms with a
review step before Send. Free-text questions accept an ordinary chat reply. A
blocked-site request offers temporary permission or refusal. For a synth, the prompt explains that allowing the site covers all of its conversations
and tasks for the time shown. Telegram accepts requests for at least one minute
and shows the exact duration from the original request. A receipt records your choice. It cannot
confirm whether the choice took effect. `/new` and `/stop` close
the current input, while other commands leave forms and cards open. A reply to an old
prompt asks first before it becomes new input, and a button press that cannot act says
why.

**Files.** Photos and documents are saved as a file added on the web is, in the
person's own Space when Storage Spaces are on, or in the synth conversation’s folder. A caption sends the file with the
message; a file without a caption waits for the next message in the same chat and topic
for up to 24 hours. Albums, split long messages and forwarded material keep their
order. Unavailable storage, oversized files and failed saves each get their own notice,
and the message can go on without the file. Send again retries the original input.

Files are delivered in the conversation that presented them. In a paused synth’s
conversation, participants can still receive previously presented files. Delivery
can include a short answer with a
single document, longer answers before their files, and suitable images as photos or
albums. A file over the limit stays available on the web, and a failed transfer offers
Retry without running the agent again, which refuses a file whose contents changed.
When a turn also asks a question, its files come first.

**Voice notes** work when the deployment already offers OpenAI or Gemini models at the
provider's own address (`HARTMESH_TELEGRAM_VOICE` chooses or switches this off). A
person agrees once to the named service, on any of their bots, and is asked again if
the service changes. The recording is held in memory only and sent to that one service;
the bot then shows what it heard and treats it as the person's typed message, including
as the answer to an open question. Notes are limited to 5 minutes each and 30 minutes
per person per local day, counted from successful transcriptions. A note interrupted by
a restart is reported as failed and is never sent to the service again.

**Bots and pages.** The service sets each bot's public name, descriptions, command menu
and picture, in the language its owner chose, and retries for 24 hours if Telegram
refuses. The ordinary chat's bot carries the product's name and a chat mark; a custom
agent's bot carries that agent's name and initials. When a model offers a page of the
web app, the answer carries up to three link buttons, built from the deployment's public
address and never from the model's text. Without a public address the buttons are left
out, and an address Telegram refuses appears as the last line of the message.

**What is kept.** Telegram bookkeeping is kept for a limited time: incoming messages for
7 days, delivered messages for 30 days, and acts and bot history for 400 days. A
delivered message that a live button or an unfinished delivery still needs stays until
that ends. **Try again** works for 7 days, because it resends the incoming message;
after that the bot says it is no longer waiting. These limits keep running while
Telegram is off or paused.

**Operating it.** Commands run inside the Gateway container with its rendered
configuration and environment: `python -m app.telegram_bots.cli status` (`--owner
<account id>` includes that person's links), `adopt`, `resume`, and `remove --owner
<disabled account id>`. For a local-password account, `remove --local-account <email>`
removes bot links while leaving the account's password usable. Every command prints one
JSON document. Status reads an existing database without upgrading it or opening a
Telegram client. The account command's `disable` reports how many held bindings are
Telegram bots as `telegram_bots`, and `enable --restore-held` does the same under
`restored`.

A known Docker-host change pauses polling until an operator adopts the new host, and a
best-effort startup check can pause a deployment when another deployment appears to
poll the same bots. Adopt and resume take effect at the next Gateway start and do not
clear a bot's action pause. Concurrent copies must have Telegram disabled before their
first boot, since the automatic checks cannot identify every copy or elect the rightful
deployment.

For how a turn runs, see [turn execution](backend/docs/TELEGRAM_TURN_EXECUTION.md) and
[publication custody](backend/docs/TELEGRAM_PUBLICATION_CUSTODY.md). A turn's answer is
sealed with its run ([durable output evidence](backend/docs/RUN_OUTPUT_EVIDENCE.md)),
with an inventory of what it presented
([terminal output inventory](backend/docs/RUN_OUTPUT_INVENTORY.md)). Output capture is
for the Gateway's own callers.

Output capture also supports ordinary persistent-agent conversations through
their admitted Home. A missing root or changed access yields incomplete evidence;
output observations do not grant permission to download the files.
Trusted channel runs can use the same persistent conversation authority, with
current access checked again before a saved reply is returned.

##### Other channels

DeerFlow supports receiving tasks from messaging apps. Channels auto-start when configured — no public IP required for any of them.

Generated-file replies explain when a channel cannot send attachments. If some or all uploads fail, DeerFlow sends one combined notice naming the unsent files when the platform still accepts replies. Successful uploads add no duplicate confirmation. Files remain in the DeerFlow conversation; an expired reply window is logged without switching to proactive messaging.

Cancelling a channel restart discards its pending configuration reload, preserving newer runtime settings applied afterward.

Invalid UTF-8 in `channels/store.json` follows the same recovery policy as malformed JSON:
SQL migration warns and skips the file, leaving it unchanged so channels can start; the
memory backend's JSON store warns and starts empty, replacing the file on its next write.

On Windows, JSON runtime channel-config saves wait for a competing file-lock holder
without the operating system's roughly ten-second cutoff. A wait reaching 50 retries
(about ten seconds) logs the lock-file path once; permanent lock errors fail immediately.

Conversation-binding, runtime channel-credential and WeChat auth-state saves preserve the original
persistence failure when staged-file cleanup also fails. Remaining cleanup still runs, and warnings
identify copies that could not be removed. Buzz keeps failed snapshots available for retry, even if
cleanup or logging fails.

On startup, runtime credential and WeChat auth stores remove their own `.<state-file>.deerflow-*.tmp`
staging files older than 24 hours. Fresh files, symlinks and unrelated files are preserved. Older
anonymous `tmp*.tmp` files require manual inspection because their writer cannot be identified safely.

DeerFlow can also expose user-owned IM channel connections in the workspace UI. When `channel_connections` is enabled, logged-in users can bind Telegram, Slack, Discord, Feishu/Lark, DingTalk, WeChat, WeCom, QQ, or Buzz from Settings > Channels. It reuses the existing outbound `channels.*` transports, so no public IP or provider callback URL is required. Incoming IM messages then run under the connected DeerFlow user account. See [IM Channel Connections](backend/docs/IM_CHANNEL_CONNECTIONS.md) for setup and security notes. Buzz backlog paging stops with a warning if timestamp-based queries cannot advance, and channel removal closes both live and backlog subscriptions.

For Discord and Buzz, the local and Docker launchers detect the required optional
dependencies when both `channel_connections.enabled` and the corresponding
`channel_connections.<provider>.enabled` are `true`. Selecting Discord in
`make setup` sets these flags. A nonempty `UV_EXTRAS` overrides configuration
auto-detection, so include `discord` or `buzz` there if you set it manually.

Inbound channel attachments finish started filesystem writes before cancellation releases their buffers. Channels can register a write-failure notification handler; a failed attachment is omitted from model input while the remaining files continue. Existing raw-byte and inline attachment readers keep their upload behavior.

| Channel | Transport | Difficulty |
|---------|-----------|------------|
| Telegram | Bot API (long-polling) | Easy |
| Slack | Socket Mode | Moderate |
| Feishu / Lark | WebSocket | Moderate |
| WeChat | Tencent iLink (long-polling) | Moderate |
| WeCom | WebSocket | Moderate |
| QQ | WebSocket (text-only C2C and group @mentions; four/five passive replies per source) | Moderate |
| DingTalk | Stream Push (WebSocket) | Moderate |
| Buzz | Nostr relay (WebSocket, NIP-42) | Moderate |

Attachments saved by the shared IM ingestion pipeline or Feishu/DingTalk's
embedded downloads keep distinct filenames, including when concurrent uploads
choose the same name. The final filename is passed to the agent and used for
sandbox sync; an existing conversation file is not overwritten.
Embedded client uploads also keep earlier same-name files under distinct names.
Renamed originals and Markdown companions retain private source snapshots and
become visible only after the complete copy is published.

Feishu and DingTalk attachment transfers return standalone temporary sandboxes
to the pool after synchronization, without interrupting an active run.

**Configuration in `config.yaml`:**

Discord's `channels.discord.allowed_guilds` accepts one positive numeric guild
ID (quoted or unquoted) or a YAML list. Unset, `null`, `[]`, or a blank string
allows all guilds. Invalid entries are ignored with a warning; any other
configured value yielding no valid ID denies every guild and logs an error.
`allowed_channels` accepts one channel ID (quoted or unquoted) or a YAML list
of IDs exempt from `mention_only`, within allowed guilds. An empty value gives
no exemptions, so `mention_only` applies everywhere when enabled.

Discord inbound attachments have a 25 MiB download limit. Oversized-file notices
show the enforced limit so senders can resize or compress the attachment.

```yaml
channels:
  # LangGraph-compatible Gateway API base URL (default: http://localhost:8001/api)
  langgraph_url: http://localhost:8001/api
  # Gateway API URL (default: http://localhost:8001)
  gateway_url: http://localhost:8001

  # Maximum queued or provider-reserved inbound messages (default: 1000)
  inbound_queue_maxsize: 1000
  # Fixed number of long-lived inbound handler workers (default: 5)
  max_concurrency: 5
  # Seconds to drain accepted work before cancelling active handlers (default: 3)
  shutdown_grace_period_seconds: 3

  # Optional: global session defaults for all mobile channels
  session:
    assistant_id: lead_agent  # or a custom agent name; custom agents are routed via lead_agent + agent_name
    context:
      thinking_enabled: true
      is_plan_mode: false
      subagent_enabled: false

  feishu:
    enabled: true
    app_id: $FEISHU_APP_ID
    app_secret: $FEISHU_APP_SECRET
    # domain: https://open.feishu.cn       # China (default)
    # domain: https://open.larksuite.com   # International

  qq:
    enabled: true
    app_id: $QQ_APP_ID
    client_secret: $QQ_CLIENT_SECRET
    allowed_users: []  # QQ OpenIDs, not QQ account numbers; empty allows all; one ID is one entry

  wecom:
    enabled: true
    bot_id: $WECOM_BOT_ID
    bot_secret: $WECOM_BOT_SECRET
    # Optional: extra host suffixes inbound media downloads may come from, in
    # addition to the built-in qq.com family and WeCom's official COS media
    # host (ww-aibot-img-1258476243.<region>.myqcloud.com); add one here if
    # WeCom rotates to a new COS account or media goes through a proxy
    allowed_media_hosts: []

  slack:
    enabled: true
    bot_token: $SLACK_BOT_TOKEN     # xoxb-...
    app_token: $SLACK_APP_TOKEN     # xapp-... (Socket Mode)
    allowed_users: []               # empty = allow all

  telegram:
    enabled: true
    bot_token: $TELEGRAM_BOT_TOKEN
    # Optional: render final Markdown replies as Telegram Rich Messages.
    rich_messages: false
    allowed_users: []               # numeric user IDs, not @usernames; empty = allow all

  wechat:
    enabled: false
    bot_token: $WECHAT_BOT_TOKEN
    ilink_bot_id: $WECHAT_ILINK_BOT_ID
    qrcode_login_enabled: true      # optional: allow first-time QR bootstrap when bot_token is absent
    allowed_users: []               # iLink user IDs; empty allows all; one ID is one entry
    polling_timeout: 35             # timing values must be positive finite seconds
    polling_retry_delay: 5
    qrcode_poll_interval: 2
    qrcode_poll_timeout: 180
    state_dir: ./.deer-flow/wechat/state
    max_inbound_image_bytes: 20971520
    max_outbound_image_bytes: 20971520
    max_inbound_file_bytes: 52428800
    max_outbound_file_bytes: 52428800
    # Inbound media downloads stream with the caps above and are restricted to
    # these host suffixes (plus *.qq.com and the cdn_base_url host by default)
    allowed_media_hosts: []

    # Optional: per-channel / per-user session settings
    session:
      assistant_id: mobile-agent  # custom agent names are also supported here
      context:
        thinking_enabled: false
      users:
        "123456789":
          assistant_id: vip-agent
          config:
            recursion_limit: 150
          context:
            thinking_enabled: true
            subagent_enabled: true

  dingtalk:
    enabled: true
    client_id: $DINGTALK_CLIENT_ID             # Client ID of your DingTalk application
    client_secret: $DINGTALK_CLIENT_SECRET     # Client Secret of your DingTalk application
    allowed_users: []                          # empty = allow all
    card_template_id: ""                       # Optional: AI Card template ID for streaming typewriter effect
```

Notes:
- `assistant_id: lead_agent` calls the default LangGraph assistant directly.
- If `assistant_id` is set to a custom agent name, DeerFlow still routes through `lead_agent` and injects that value as `agent_name`, so the custom agent's SOUL/config takes effect for IM channels.
- IM channel workers call Gateway's LangGraph-compatible API internally and automatically attach process-local internal auth plus the CSRF cookie/header pair required for thread and run creation.
- Inbound work is bounded to `inbound_queue_maxsize` pending messages plus `max_concurrency` active workers. When capacity is exhausted, socket/polling providers drop new messages before sending DeerFlow's working acknowledgment and emit a rate-limited warning. Buzz leaves its replay cursor unchanged and reconnects for relay replay; GitHub webhooks return `503`, marking the delivery failed for manual/API redelivery. Shutdown closes admission immediately, keeps channel transports available while accepted messages drain for up to `shutdown_grace_period_seconds`, then cancels and awaits active handlers before closing provider resources; the Gateway's outer timeout can cancel an incomplete shutdown without detaching those resources.
- Telegram shutdown retains ongoing cleanup across a timeout or cancellation so a retry can finish it. Stopping during startup also cancels initialization and closes the partially initialized bot's HTTP clients before retiring its worker loop. If the Telegram loop has already stopped, shutdown warns that download clients may remain open and releases the abandoned cleanup state; later stops do not repeat that warning.
- Operators can [choose the chat apps available for setup](deploy/compose/README.md#offering-chat-apps) and provide their icons.
- Send `connect` followed by your code in a direct message when the app reserves slash commands. Check the account named in the confirmation. In Slack, a connecting message sent in a channel connects nothing, and its code then works for the sender alone. The Slack bot explains once per account, below its first answer, how to continue. Slack reports an active connection only after sign-in and while its socket is connected.
- Slack stop waits up to five seconds for an in-flight Socket Mode connection and its cleanup. If cleanup is still pending, the previous instance stays tracked and a restart can be retried after it finishes. SDK cleanup failures report their original error and remain retryable.
- In Telegram private chats, text, attachment and streaming replies (including "Working on it...") can still be delivered if their referenced user or bot message was deleted, such as after clearing chat history during a run. Group reply-target requirements remain unchanged to preserve forum routing.
- In Telegram groups, replying to a delivered bot response or attachment continues its DeerFlow conversation. Reply mappings survive restarts and stay scoped to the user's connection when one is bound. New, unrelated group messages still start separate conversations; private-chat routing is unchanged.
- New Telegram final-reply sends use the bot API's rate-limit wait up to 60 seconds per retry. Missing, invalid, or shorter hints use the usual backoff. The "Working on it..." acknowledgment is best effort.
- Feishu/Lark now queues rapid follow-up messages per mapped DeerFlow `thread_id` instead of immediately surfacing the generic busy reply, and topic replies keep a per-message card with a compact source-message preview across queued/running/final patches.
- Streaming IM channels treat backend `error` events like transport failures and follow the same reply and retry path. The channel logs the error type and message for diagnosis.

Set the corresponding API keys in your `.env` file:

```bash
# Telegram
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrSTUvwxYZ

# Slack
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...

# Feishu / Lark
FEISHU_APP_ID=cli_xxxx
FEISHU_APP_SECRET=your_app_secret

# WeChat iLink
WECHAT_BOT_TOKEN=your_ilink_bot_token
WECHAT_ILINK_BOT_ID=your_ilink_bot_id

# WeCom
WECOM_BOT_ID=your_bot_id
WECOM_BOT_SECRET=your_bot_secret

# DingTalk
DINGTALK_CLIENT_ID=your_client_id
DINGTALK_CLIENT_SECRET=your_client_secret
```

**Telegram Setup**

This is the one deployment-wide bot of the upstream channel configuration, not the
bots above. The Compose bundle keeps it closed and refuses to render it.

1. Chat with [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the HTTP API token.
2. Set `TELEGRAM_BOT_TOKEN` in `.env` and enable the channel in `config.yaml`.
3. The bot accepts inbound text, photos, and documents (with or without captions). Hosted Bot API downloads are limited to 20 MB per attachment.

**Slack Setup**

Where your service provider has a Slack app of its own, an administrator needs
none of these steps: Settings > Channels > Apps for the company > Set up >
**Add to Slack**. See [the provider's Slack app](deploy/compose/README.md#the-providers-slack-app).
Otherwise:

1. Create a Slack App at [api.slack.com/apps](https://api.slack.com/apps) → Create New App → From scratch.
2. Under **OAuth & Permissions**, add Bot Token Scopes: `app_mentions:read`, `chat:write`, `im:history`, `im:read`, `im:write`, `files:write`.
3. Enable **Socket Mode** → generate an App-Level Token (`xapp-…`) with `connections:write` scope.
4. Under **Event Subscriptions**, subscribe to bot events: `app_mention`, `message.im`.
5. Set `SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN` in `.env` and enable the channel in `config.yaml`.

**Feishu / Lark Setup**

1. Create an app on [Feishu Open Platform](https://open.feishu.cn/) → enable **Bot** capability.
2. Add permissions: `im:message`, `im:message.p2p_msg:readonly`, `im:resource`.
3. Under **Events**, subscribe to `im.message.receive_v1` and select **Long Connection** mode.
4. Copy the App ID and App Secret. Set `FEISHU_APP_ID` and `FEISHU_APP_SECRET` in `.env` and enable the channel in `config.yaml`.
5. The bot supports inbound text, image, and file messages. Inbound attachment downloads are limited to 20 MB per attachment. A reply longer than one card (about 8,000 CJK characters) continues in further cards, up to 10 per answer.
6. _(Optional)_ Interactive clarification cards: set `card_interaction_enabled: true` under `channels.feishu` to let the agent's option-based clarifications render as clickable button cards, preserving any background context before the question. Then, in the developer console, open **Callback Configuration** (回调配置 — a separate tab from **Event Subscriptions**), subscribe to `card.action.trigger` in **Long Connection** mode, and publish a new app version. A click resolves the clarification exactly like typing the choice; only the user who triggered the clarification can operate its card. Button answers are saved in the conversation history, and subsequent clarifications continue in the same thread.

If the SDK repeatedly logs `CERTIFICATE_VERIFY_FAILED`, see [Feishu / Lark TLS troubleshooting](backend/docs/IM_CHANNEL_CONNECTIONS.md#feishu--lark-tls-troubleshooting) to check the Gateway's CA trust configuration.

Scheduled-task result and lifecycle notices can also be pushed to a bound Feishu/Lark user, without a new inbound message. They use the same notification outbox and localized summaries as WeCom. The app must be able to send to that user; see [Feishu scheduled-task notifications](backend/docs/IM_CHANNEL_CONNECTIONS.md#feishu-scheduled-task-notifications).

**WeChat Setup**

1. Enable the `wechat` channel in `config.yaml`.
2. Either set `WECHAT_BOT_TOKEN` in `.env`, or set `qrcode_login_enabled: true` for first-time QR bootstrap.
3. When `bot_token` is absent and QR bootstrap is enabled, watch backend logs for the QR content returned by iLink and complete the binding flow.
4. After the QR flow succeeds, DeerFlow persists the acquired token under `state_dir` for later restarts.
5. For Docker Compose deployments, keep `state_dir` on a persistent volume so the `get_updates_buf` cursor and saved auth state survive restarts.
6. Outbound images/files enforce `max_outbound_image_bytes` / `max_outbound_file_bytes` (20 MiB / 50 MiB defaults) while reading, including files that grow after resolution. Oversize reads are rejected before encryption/upload instead of sending a truncated prefix. Non-positive limits disable the corresponding cap.
7. `allowed_users` takes iLink user IDs. Unset, `null`, `[]`, or a blank string allows everyone. A single ID is one entry, not a sequence of characters, and an unquoted integer-valued number is stored as that integer's text. A scalar string containing commas or interior whitespace logs a warning but remains one literal ID; use a YAML list for multiple IDs. Invalid entries are ignored with a warning; any other configured value that yields no valid ID denies every user and logs an error. `/connect` is still accepted before that check, and a denied sender is dropped before inbound media is downloaded.
8. Shutdown waits for in-flight cursor writes. On token expiry, DeerFlow persists the cursor reset and removes the saved token before completing poller cancellation.
9. Inbound attachments keep separate staged copies even when filenames match within one message or across messages. Their original filenames are preserved for upload ingestion. Private staged copies are removed after ingestion or when a message is dropped or fails.
10. WeChat server long-poll hints are accepted from 1 through 300 seconds. Invalid hints leave the last accepted value in use, or `polling_timeout` if no hint has been accepted. Set `respect_server_longpoll_timeout: false` to always use the configured value.

**WeCom Setup**

1. Create a bot on the WeCom AI Bot platform and obtain the `bot_id` and `bot_secret`.
2. Enable `channels.wecom` in `config.yaml` and fill in `bot_id` / `bot_secret`.
3. Set `WECOM_BOT_ID` and `WECOM_BOT_SECRET` in `.env`.
4. Make sure backend dependencies include `wecom-aibot-python-sdk`. The channel uses a WebSocket long connection and does not require a public callback URL.
5. The current integration supports inbound text, image, and file messages. Final images/files generated by the agent are also sent back to the WeCom conversation.

**DingTalk Setup**

1. Create a DingTalk application in the [DingTalk Developer Console](https://open.dingtalk.com/) and enable **Robot** capability.
2. Set the message receiving mode to **Stream Mode** in the robot configuration page.
3. Copy the `Client ID` and `Client Secret`, set `DINGTALK_CLIENT_ID` and `DINGTALK_CLIENT_SECRET` in `.env`, and enable the channel in `config.yaml`.
4. *(Optional)* To enable streaming AI Card replies (typewriter effect), create an **AI Card** template on the [DingTalk Card Platform](https://open.dingtalk.com/document/dingstart/typewriter-effect-streaming-ai-card), then set `card_template_id` in `config.yaml` to the template ID. You also need to apply for the `Card.Streaming.Write` and `Card.Instance.Write` permissions.

DingTalk's Markdown fallback displays tables as labeled blockquotes, preserving escaped pipes (`\|`) within cells and empty leading or trailing cells so values stay under the correct column labels.


DingTalk token caching uses a two-hour fallback when the provider's token lifetime is invalid or no longer than the five-minute refresh margin, avoiding a refresh on every request.

When DeerFlow runs in Docker Compose, IM channels execute inside the `gateway` container. In that case, do not point `channels.langgraph_url` or `channels.gateway_url` at `localhost`; use container service names such as `http://gateway:8001/api` and `http://gateway:8001`, or set `DEER_FLOW_CHANNELS_LANGGRAPH_URL` and `DEER_FLOW_CHANNELS_GATEWAY_URL`.

**Commands**

Once a channel is connected, you can interact with DeerFlow directly from the chat:

| Command | Description |
|---------|-------------|
| `/new` | Start a new conversation |
| `/status` | Show current thread info |
| `/models` | List available models |
| `/model [name\|default]` | Show or pin the current conversation's model |
| `/memory` | View memory |
| `/agent list` | List your Custom Agents |
| `/agent use <name>` | Start a new conversation with a Custom Agent |
| `/help` | Show help |

> Messages without a command prefix are treated as regular chat — DeerFlow creates a thread and responds conversationally.

Agent selection is conversation-scoped: `/agent use <name>` starts a fresh conversation and pins that Custom Agent in the thread metadata. Existing conversations never switch agents midway, the selection survives a Gateway restart, and opening the IM-created thread in the Web UI continues through the same Custom Agent.
Use `/agent use lead_agent` to return to the default agent in a new conversation.

Model selection is conversation-scoped too: `/model <name>` pins a model to the *current* conversation — validated against the caller-visible model list, kept for this person like a choice in the browser, and applied from the next message without starting a new conversation. `/model` shows the effective model and its source, `/model default` clears the pin, and `/models` reports the pinned model.

Chat apps identify a model change above the answer. Managed Telegram
also sends that line before a reply containing only files. When no model can
respond, administrators get directions to AI models on the web. Others
are asked to contact an administrator. In Telegram, **Try again** lets
you retry an outage. If the model rejected the message, edit it first.

#### Request Trace Correlation

Every Gateway HTTP response carries an `X-Trace-Id` header. The id is inherited
from an inbound `X-Trace-Id` when the caller sends one and generated otherwise, so
a proxy or an upstream service can pin one id across services. It needs no
configuration and cannot be turned off.

The same id stays attached to work that outlives the HTTP response: the detached
run task, any subagents it delegates to, and the background memory-update threads.
It is recorded as `deerflow_trace_id` on the run record (visible in the runs API),
in the thread's checkpoint metadata, and in Langfuse traces. Scheduled tasks, MCP
task notification runs, and IM channel messages start outside HTTP and mint their
own id per occurrence.

Log records carry that id only when enhanced logging is on:

```yaml
logging:
  enhance:
    enabled: true   # print trace_id into log records
    format: text    # or json
```

This is off by default because turning it on changes the log format. `logging` is
restart-required, so edit `config.yaml` and restart the Gateway. The setting
affects log output only — the id, the response header, and the run metadata are
unaffected.

`deerflow_trace_id` is a DeerFlow correlation id: it is not a run id, and it is not
a provider's native trace id. It is not a lookup key either — nothing resolves a
thread or a run from it; use it to correlate log lines. A `deerflow_trace_id` sent
in a run request's `metadata` or `config.context` is ignored and overwritten, so
the response header, the logs, and the persisted run can never disagree. To pin a
correlation id, send the `X-Trace-Id` header.

Gateway run history also records one terminal `run.delivery` receipt per run,
including zero-output and crash-recovered runs. The receipt is persisted before
the durable terminal run status during normal execution. Orphan recovery first
atomically claims an expired lease and then idempotently backfills the receipt,
so a stale recovery scan cannot overwrite a live run's detailed delivery facts.
Receipt persistence remains best-effort during an event-store outage. Runs that
fail checkpoint preflight (or are cancelled while waiting for prior
finalization) keep the existing completion-data behavior: they receive the
zero-delivery receipt but do not overwrite RunStore completion fields with an
empty snapshot.

SQL-backed run settlement coordinates with lease renewal through the database
commit acknowledgment. A heartbeat waits for the owning writer's result instead
of prematurely stopping a run that has just committed; lease expiry still stops
unconfirmed workers, and late responses cannot restore their authority.

When `tool_progress.enabled` is true, the same run event history also records
result-quality guard phase changes. It records loop-detection decisions and
deferred MCP tool promotions for both the lead agent and ordinary task
subagents. Promotion
events identify deferred-tool names selected by `tool_search`, without copying the search query, routing keywords,
schemas, arguments, results, or catalog hash into the promotion event itself.

#### LangSmith Tracing

DeerFlow has built-in [LangSmith](https://smith.langchain.com) integration for observability. When enabled, all LLM calls, agent runs, and tool executions are traced and visible in the LangSmith dashboard.

Add the following to your `.env` file:

```bash
LANGSMITH_TRACING=true
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_API_KEY=lsv2_pt_xxxxxxxxxxxxxxxx
LANGSMITH_PROJECT=xxx
```

#### Langfuse Tracing

DeerFlow also supports [Langfuse](https://langfuse.com) observability for LangChain-compatible runs.

Add the following to your `.env` file:

```bash
LANGFUSE_TRACING=true
LANGFUSE_PUBLIC_KEY=pk-lf-xxxxxxxxxxxxxxxx
LANGFUSE_SECRET_KEY=sk-lf-xxxxxxxxxxxxxxxx
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

If you are using a self-hosted Langfuse instance, set `LANGFUSE_BASE_URL` to your deployment URL.

**Trace correlation fields.** Every agent run is annotated with Langfuse's reserved trace attributes so the Sessions and Users pages light up automatically:

- `session_id` = LangGraph `thread_id` — groups every trace of the same conversation
- `user_id` = effective user from `get_effective_user_id()` (falls back to `default` in no-auth mode)
- `trace_name` = assistant id (defaults to `lead-agent`)
- `tags` = `[env:<DEER_FLOW_ENV>, model:<model_name>]` (built-in Gateway lead-agent and embedded client runs tag the selected model after default or fallback resolution; custom graph factories may only provide the requested model; the environment tag is omitted when unset)
- `metadata.deerflow_trace_id` = DeerFlow request correlation id, matching `X-Trace-Id` when request trace correlation is enabled

These are injected into `RunnableConfig.metadata` at the graph invocation root for both the gateway path (`runtime/runs/worker.py::run_agent`) and the embedded path (`client.py::DeerFlowClient.stream`), so any LangChain-compatible callback can read them. Set `DEER_FLOW_ENV` (or `ENVIRONMENT`) to tag traces by deployment environment.

#### Monocle Tracing

DeerFlow also supports [Monocle](https://github.com/monocle2ai/monocle), an OpenTelemetry-based tracer for agentic applications. It records each run end-to-end: LLM calls, agent steps, and tool and MCP invocations, with their inputs, outputs, timings, and token counts.

Add the following to your `.env` file:

```bash
MONOCLE_TRACING=true
MONOCLE_EXPORTERS=file          # file, console, okahu, s3, blob, gcs (default: file)
OKAHU_API_KEY=okh_xxxxxxxx      # required only for the `okahu` exporter
```

Each run writes one trace file to `.monocle/`; open it in the [Monocle VS Code extension](https://marketplace.visualstudio.com/items?itemName=OkahuAI.monocle-apptrace) to inspect the span timeline and token counts. Connect to [Okahu](https://www.okahu.ai), an agent-observability platform, to analyze traces across runs and run trace-based and agentic evaluations (via the `okahu` exporter).

Traces capture span inputs and outputs verbatim — prompts, tool arguments, and model responses — plus token usage and timings. The `file` exporter keeps them on local disk and never rotates or cleans them up, so prune `.monocle/` periodically; the remote exporters (`okahu`, `s3`, `blob`, `gcs`) send that same data off-box, so enable only destinations you trust. Monocle is initialized once at Gateway startup: a configuration error (unknown exporter, missing `OKAHU_API_KEY`) is logged there and tracing stays off until the Gateway restarts.

#### Using Multiple Providers

LangSmith and Langfuse attach as LangChain callbacks, so you can enable both and DeerFlow reports each run to both. If an enabled provider is missing required credentials or fails to initialize, DeerFlow fails fast and names it. Monocle uses a global OpenTelemetry provider rather than a callback; Langfuse shares that provider, so all three can run together. Because both span processors sit on the same shared provider, Monocle's exporters also see Langfuse's spans when both are enabled.

For Docker deployments, tracing is disabled by default. Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in your `.env` to enable it.

#### Existing-Run Stream Actions

Existing-run SSE joins are observation-only on `GET`: supplying
`action=interrupt|rollback` returns `405`. Cancellation on this stream route is
`POST`-only and requires the `runs:cancel` permission. Accordingly, the OpenAPI
contract exposes `action` and `wait` only on `POST`; the `GET` operation exposes
only its path parameters.

The first accepted stop action wins. If you interrupted a reply, a later
rollback request returns 409. A 202 means the server accepted a request.
Check the thread before relying on restored state. Rollback cannot undo
changes to files or external services. See [cancellation and recovery](docs/guide/api-and-client.md#cancellation-and-recovery).

#### Personal Access Tokens

Non-interactive clients (CI pipelines, scripts, server-to-server integrations)
can call the Gateway API with a **personal access token (PAT)** instead of a
browser session. Create one while logged in via `POST /api/v1/auth/pats` — the
raw `dfp_...` value is shown exactly once; only its SHA-256 digest is stored —
then send it as a Bearer credential:

```http
POST /api/threads/search
Authorization: Bearer dfp_...
Content-Type: application/json

{}
```

Each token runs with its owning user's identity (owner filtering and per-user
memory keep working), carries a scope set that can only narrow that user's
permissions, and is admitted only to the thread/run lifecycle routes — every
other route answers `403` to PAT callers, and a PAT never carries admin
capability. Tokens can be listed and revoked at any time; revocation is
immediate. PATs require a database backend (SQLite/PostgreSQL). Full
reference: [API Reference — Personal Access Tokens](backend/docs/API.md#personal-access-tokens).

## From Deep Research to Super Agent Harness

DeerFlow started as a Deep Research framework — and the community ran with it. Since launch, developers have pushed it far beyond research: building data pipelines, generating slide decks, spinning up dashboards, automating content workflows. Things we never anticipated.

That told us something important: DeerFlow wasn't just a research tool. It was a **harness** — a runtime that gives agents the infrastructure to actually get work done.

So we rebuilt it from scratch.

DeerFlow 2.0 is no longer a framework you wire together. It's a super agent harness — batteries included, fully extensible. Built on LangGraph and LangChain, it ships with everything an agent needs out of the box: a filesystem, memory, skills, sandbox-aware execution, and the ability to plan and spawn sub-agents for complex, multi-step tasks.

Use it as-is. Or tear it apart and make it yours.

## Core Features

### The first day

A new chat greets people until their first answer. If the page has already shown
“New chat” while waiting for the server, a late greeting won't replace it.
The heading moves up if a longer draft or a shorter screen leaves less room.
When the page loads in time, people can start with shared synths and suggestions
from the tenant's or the product pack's `starters.json`. Administrators also see
a link to the setup steps. A row goes once it has been used, or seen on enough days.
"Who can see what" in Settings names the readers of a chat, its place of storage
and the companies behind the models. The assistant answers such questions from the same
facts.

### Token usage dashboard

Open **Token usage** in the workspace sidebar (`/workspace/usage`) to review
your recorded tokens over the last 7 or 30 days, daily input/output totals,
cache-hit input tokens by model, and paginated run history with failure filters.
Run history covers all dates independently of the selected chart period.
Conversation links use each run's recorded assistant to open the default or
matching custom-agent chat.
Periods with no recorded runs show an empty message without a date axis or
zero-filled daily details; runs with zero reported tokens still show details.

Reporting requires `runs:read` permission and a SQLite or PostgreSQL database;
it is unavailable in the static demo. Counts reflect persisted provider usage,
may be incomplete during active runs or when providers omit usage, and are not
a provider bill. Cache hits are included in input tokens, and each model call's
cache hits count only up to that call's input tokens. Daily buckets use the
browser's current UTC offset and attribute a run to its creation date.
`GET /api/console/usage` also accepts an IANA `timezone`, such as
`America/New_York`. The reporting window and the daily totals of runs and batch
items then follow that zone's calendar days across daylight saving changes. It
overrides `tz_offset_minutes`, and an unknown zone returns 422.
The page reuses the existing `/api/console` APIs; their optional cost and currency
fields and server-side pricing configuration remain supported. Cost and currency
are answered to an administrator only; for anybody else, and for a personal
access token, they are `null`.
See [dashboard behavior and design](frontend/docs/token-usage-dashboard.md).

Streamed chats through the DeepSeek adapter count each token once when the
provider repeats cumulative usage. The adapter also preserves reported
cache-read and cache-write counts in message usage metadata.

### Workspace

The workspace keeps a collapsed icon sidebar visible on narrow screens. Its
toggle opens the full navigation drawer; closing the drawer returns to the icon
bar without changing your saved desktop sidebar preference. Navigating to another
page also closes the mobile drawer and preserves the destination page's focus.
Dismissing the drawer returns keyboard focus to the control that opened it.
The Agents gallery header wraps to the available width so its import and create
actions remain visible beside the compact sidebar on narrow screens.

### Skills & Tools

Agents can call the read-only `inspect_run_status` tool to inspect visible run
token usage, message and tool-call counts, an approximate context-window fill,
and whether a summary or unfinished to-dos exist. It returns counts only, not
conversation or to-do text. Token counts depend on provider usage metadata;
compaction can remove earlier messages, and context fill is unavailable when
the model has no configured `context_window` or its latest response reports no
input usage. It is also unavailable after a subagent dispatch because subagent
usage may be attributed to that response. The result identifies whether a
current-run boundary is known.

Open **Capability Center** from the workspace sidebar to manage **Plugins**
(MCP servers and Lark/Feishu integration) and **Skills**. Both catalogs support
search; skill cards show concise descriptions with full descriptions in a detail
view. Built-in and user-created/imported skills are listed separately. The
Community tab supports importing `.skill` archives into My skills.
General preferences remain in Settings.

Failed skill requests retain their HTTP error status and a readable fallback
when the server returns an unusable error body.

The **ppt-generation** skill applies photo EXIF orientation before fitting and
embedding slide images, so rotated or mirrored photos retain their displayed
orientation.

The **ppt-generation** skill preserves transparent slide images when composing a presentation, including grayscale and palette PNG transparency.

Administrators can see **Could not load** warnings in Capability Center > Skills
when their own custom skill's `SKILL.md` contains invalid YAML. Warnings show the
package-relative file and, when available, its line and column, with a quoting
hint for unquoted colon values. Fix the file on disk and select **Reload skills**
to refresh the list and invalidate skill prompt caches for subsequent runs;
active runs retain their existing snapshot. This covers caller-owned custom
skills only, excluding legacy/global, public, integration, and external linked
packages. These warnings cover YAML syntax errors only: missing frontmatter,
non-mapping metadata, missing/invalid name or description, invalid allowed-tools
or required-secrets declarations, non-UTF-8 files, and file-read failures
(including permission denied) are not reported. A missing warning does not
establish that a package is valid or readable. The scope note remains visible
even when there are no YAML warnings; check Gateway logs for other load failures.
Parsing remains strict and invalid skills stay unavailable to agents.

#### Read-only knowledge sources

Three retrieval tools can be configured independently in `tools[]`: document
`knowledge_search`, published `knowledge_entries_search` through the
[WeKnora plugin](examples/deerflow-extension-weknora/README.md), and
`entity_relations_search` through the optional
[LightRAG plugin](examples/deerflow-extension-lightrag/README.md). Remove a tool
entry to disable it. They share scope admission, source validation, budgets and
citation rendering. Wiki queries that return no pages retry up to four individual
keywords within the same authorized base. Unsupported filters fail closed;
multiple providers with different resource namespaces support only all/disabled scope. The new adapters
have offline coverage and [local live validation](examples/deerflow-extension-lightrag/VALIDATION.md)
with bge-m3 and GLM-5.3; see that record for coverage limits.

Configure `knowledge_search` with either
`deerflow.community.ragflow.tools:knowledge_search_tool` or
`deerflow.community.lightrag.tools:knowledge_search_tool` in `config.yaml`.
Both support attributable retrieval evidence. Both clients load HTTP client
TLS trust in a worker thread before asynchronous requests, keeping synchronous
certificate loading off the event loop. LightRAG and RAGFlow responses
without complete provider locators use the shared DeerFlow source contract;
complete RAGFlow responses retain their existing citation snapshots and scope
controls. Knowledge citations show the
provider, document title, and retrieved excerpt in chat, including after reload
and when a subagent performed the retrieval. Missing page numbers and public
URLs remain absent; sources without a URL are readable as local evidence.
Inline citations remain readable after Markdown sanitization, and supplied page
numbers use the selected interface language.
Shared knowledge results skip entries that exceed the remaining output budget
and retain later fitting entries in provider order. Retained citations stay
paired with their visible evidence.
Copying a source reference produces a Markdown link that escapes brackets in the
visible title and wraps a URL containing parentheses in angle brackets, so the
copied reference stays a valid link. New providers use the shared
envelope; existing RAGFlow citation histories remain supported.
Expand a completed subtask card to inspect its report's forwarded knowledge
sources, including when reopening a saved conversation.
Shortened mixed-provider task reports remove dangling citation fragments
without flattening retained shared-source links.
Existing web citations and the text-only Python `knowledge_search(query)` APIs
remain supported. No knowledge management service or page is required.
See [the knowledge contract guide](backend/docs/KNOWLEDGE.md).

Knowledge scope selection also works with operator-installed read-only Provider
extensions. The shared selector shows only the filters a Provider supports:
knowledge-base selection requires a catalog and dataset filtering; file
selection additionally requires document listing and document filtering.
Unsupported or inaccessible filters fail without expanding the search scope.
Choosing no knowledge search stops retrieval before loading the Provider.
Provider resource IDs are preserved up to 256 Unicode code points; longer IDs
are rejected without truncation.
RAGFlow keeps its existing configuration and citations, and search-only
Providers remain usable without a catalog or management page. See the
[offline Provider example](examples/deerflow-extension-knowledge/README.md)
for extension registration and configuration. The installable
[WeKnora read-only extension](examples/deerflow-extension-weknora/README.md)
targets WeKnora v0.8.3 and adds knowledge-base/document selection and shared
retrieval citations. Configure explicit user-to-workspace credential bindings,
or opt into shared read-only access for authenticated users without maintaining
a user-ID list. Resource authorization remains with WeKnora. The extension directory includes
its installation guide.

The optional [knowledge platform extension](examples/deerflow-extension-knowledge-platform/README.md)
adds connection policies, hierarchical spaces, members and explicit resource sharing.
Space-routed management retains existing administrator and Provider grants. It is
disabled by default and includes no management page or global chat retrieval ACL.

The optional [knowledge center extension](examples/deerflow-extension-knowledge-center/README.md)
adds an independently enabled workspace page for authorized spaces, file/URL/text
ingestion and document processing snapshots. It consumes the platform and management
APIs; it does not grant permissions or add entry editing, versions, graph browsing,
complete document/task directories or Trace. Retrieval works without it.

The optional [knowledge management extension](examples/deerflow-extension-knowledge-management/README.md)
adds administrator-authorized file, URL and manual ingestion, processing status,
reprocessing and cancellation through WeKnora. Parsing, indexing and optional
Wiki/graph generation remain upstream. It is disabled by default, requires
explicit resource/operation grants, and installs no management page. Its
provider-independent API is covered by offline contract tests. Real ingestion,
GLM-5.3/BGE integration, browser citation replay and observed limitations are
recorded in the [acceptance report](examples/deerflow-extension-knowledge-management/VALIDATION.md).

Skills are what make DeerFlow do *almost anything*.

A standard Agent Skill is a structured capability module — a Markdown file that defines a workflow, best practices, and references to supporting resources. DeerFlow ships with built-in skills for research, report generation, slide creation, web pages, image and video generation, and more. But the real power is extensibility: add your own skills, replace the built-in ones, or combine them into compound workflows.

For MiniMax, the [video-generation skill](skills/public/video-generation/SKILL.md)
accepts `MINIMAX_VIDEO_RESOLUTION` and `MINIMAX_VIDEO_DURATION` (integer seconds).
Unset overrides use the provider defaults. Invalid duration strings fail before
the script submits a request.

The video-generation skill derives reference-image MIME metadata from `.png`,
`.jpg`, `.jpeg`, `.webp`, and `.gif` filename extensions (case-insensitive). A
submitted reference with a missing or unrecognized extension raises a clear error
before API submission. Filenames must match their contents; image bytes are not
validated or converted, and provider-specific format restrictions still apply.

The [music-generation skill](skills/public/music-generation/SKILL.md#output-handling) preserves existing output when the provider returns malformed, empty or unrecognized audio.

The bundled skill-creator trigger evaluator drains CLI output through EOF, so a completed subprocess does not turn a recorded skill trigger into a false negative.
The bundled skill-creator description optimizer reads YAML frontmatter consistently with skill validation, preserving quoted strings and multiline descriptions. Its scripts require PyYAML, as does the skill package validator. Invalid skill metadata is reported on stderr with a nonzero exit status rather than a traceback.

Skills are loaded progressively — only when the task needs them, not all at once. This keeps the context window lean and makes DeerFlow work well even with token-sensitive models.

The bundled video-generation command reports failures on stderr and exits with
status 1, including when the selected provider has no API key. Callers can check
the exit status before presenting an output file.

The bundled podcast-generation command returns a nonzero exit status and writes
diagnostics to stderr when generation fails. Callers can check the status before
presenting audio; an existing MP3 or generated transcript is not proof of success.

The bundled chart-visualization command does the same for an unknown chart tool,
a spec missing `tool`, or a chart-service HTTP failure. Successful chart URLs,
including spreadsheets (`generate_spreadsheet`), stay on stdout. A mixed batch
still prints URLs for the charts that succeeded, then exits with status 1.

When deferred skill discovery is enabled, `describe_skill` ranks installed skills by bounded, Unicode-normalized intent-term coverage across names and descriptions. Natural multi-term requests can therefore find a relevant skill without requiring one exact phrase, while exact `select:` and required-name `+prefix` lookups remain available. Ranked searches use up to 256 characters and return up to five results; exact `select:` lists are not truncated and return all requested catalog matches.

A skill directory is a package boundary: once DeerFlow finds its `SKILL.md`, nested `SKILL.md` files under that package (for example evaluation fixtures) remain supporting data and are not registered as runtime skills. This applies to managed integration packs as well as public and custom skills. Namespace directories without their own `SKILL.md` can still group nested skills.

Discovery follows operator-managed directory symlinks, but skips links back to an ancestor directory so a cyclic namespace does not repeatedly rescan the same tree. Independent links to the same external skill tree remain supported.

Skill Markdown and bundled text resources use UTF-8. Skill-creator CLI and review utilities read and write text explicitly as UTF-8 so localized skills behave consistently across operating systems.

For standalone skill exports, the bundled skill creator's `scripts/package_skill.py` can be run by file path from any directory, or as `python -m scripts.package_skill` from the skill-creator directory. Both entry points validate the skill before writing a `.skill` archive.

Custom-skill writes and security-scan staging preserve submitted line endings
on every platform, so the scanner checks the bytes that will be stored.

Skill-creator benchmark aggregation uses recorded `timing.json` token counts even
when `grading.json` already contains the run duration. Recorded zero counts are
preserved; output character counts remain a legacy proxy only when token data is missing.
Unreadable, non-UTF-8, malformed, or non-object `timing.json` data emits a warning
and is treated as missing measurements. Its token and duration fields accept finite,
non-negative numbers (including zero); invalid fields emit a warning naming the file
and field and use the existing fallback independently, preserving valid measurements
and other runs.

`SKILL.md` YAML frontmatter must open and close with `---` on its own line (trailing spaces or tabs are allowed). A line such as `---suffix` is not a closing delimiter.

Custom skill history preserves Unicode line separators inside saved content and metadata, keeping those revisions readable for history inspection and rollback. Malformed JSON history records are still rejected.

The bundled `github-deep-research` API client also works without `requests`, using
Python's standard-library HTTP client. Its fallback preserves spaces, Unicode, and
reserved characters in search queries and label filters.
File reads accept raw repository-relative paths and preserve spaces, Unicode,
`#`, `?`, and literal percent signs with either HTTP client.
Directory listings ask for the repository's own default branch, so a repository that
uses neither `main` nor `master` reports its current tree instead of a stale branch.
They indicate when GitHub or the local output limit truncates the listing.
The `issues` command excludes pull requests and follows additional pages to fill
its requested issue limit; the `prs` command remains available for pull requests.

Users can explicitly activate an enabled skill for a single turn by starting the request with `/skill-name`, for example `/data-analysis analyze uploads/foo.csv`. DeerFlow loads that skill's `SKILL.md` as hidden current-turn context while leaving the base prompt limited to skill metadata. Slash activation respects disabled skills, custom-agent skill whitelists, and existing channel commands such as `/new` and `/help`.

Data-analysis Markdown exports escape pipes and backslashes in column names and values, and render cell line breaks as `<br>` so multiline data stays within its table cell.

Data-analysis JSON exports require unique result column names. For joins that
return repeated names such as `id`, use SQL aliases (`AS left_id`, `AS right_id`)
before exporting. Duplicate names cause an error before the output file is opened,
preserving any existing file.
The CLI names the repeated columns in a short stderr error and exits nonzero,
so callers can correct their aliases without reading a traceback.
JSON exports likewise reject non-finite numbers (`NaN` and infinities), including
values nested in lists or structs, before opening the destination. Filter them
or replace them with `NULL` in SQL; the CLI reports an error and preserves any
existing output rather than writing invalid JSON.

The **data-analysis** skill preserves each CSV file or Excel sheet when names
collide across inputs. The [sandbox environment](skills/public/data-analysis/SKILL.md#workbook-fidelity)
supplies DuckDB, pandas, openpyxl and xlrd. The script reports missing
dependencies without installing packages. Use the SQL names printed by
`inspect`, such as `report` and `report_1`. You can also quote unique original
names. Apostrophes in paths and double quotes in column names are preserved.

The [analysis cache](skills/public/data-analysis/SKILL.md#caching) tracks the
ordered input names and contents. Renaming or reordering inputs rebuilds the
table map. Readers see each completed database and its map together. Damaged
entries rebuild. On POSIX, cleanup keeps the three newest completed generations
when no analysis is using the cache. Stop analyses before clearing old caches.

CSV, JSON and Markdown exports accept bare filenames such as `report.csv`
in the current working directory as well as nested relative and absolute paths.
Choose a report filename separate from every input in `--files`. The analysis
script refuses to export over an input, even through a symbolic link or hard
link. It can still update an existing, separate report.

After an answer loads skills, its toolbar includes **Skills used**. Hover over or click the icon to see the skills and their sources; hovering a skill name underlines it. Select a skill to inspect its `SKILL.md` in the resizable side panel (a drawer on mobile). The view uses snapshots captured during successful configured read-tool loads or explicit slash activation, so later edits or removal of a skill do not rewrite its history. Repeated loads appear once per run, in first-load order. Range reads and bounded snapshots are labeled as partial; older conversations without captured evidence do not show this menu. Copy returns the captured Markdown, including YAML frontmatter. Package-relative links and images remain readable references rather than navigating away from the conversation. Skill loads performed through other tools, such as shell commands, are not inferred from answer text.

A skill's `allowed-tools` frontmatter is compatibility metadata carried for interop with other agent frameworks: DeerFlow parses, validates, exports, and describes it, but it never filters model-visible tool schemas, refuses tool calls, or rewrites tool-search promotions. Merely enabling, advertising, or listing a skill in a custom agent or subagent `skills` allowlist never changes an agent's toolset either. Real tool authority lives in Agent configuration and authorization: assembly-time provider filtering, runtime Guardrail enforcement, guardrail allowlists, and the deferred-promotion catalog own the permission ceiling. Skill visibility and activation remain independently enforced: slash activation honors disabled skills and custom-agent whitelists, and the `skill:activate` authorization decision still gates both explicit slash activation and autonomous `SKILL.md` loads.

When you install `.skill` archives through the Gateway, DeerFlow accepts standard space-separated `allowed-tools`, optional frontmatter metadata, and the Claude-compatible `argument-hint` field instead of rejecting otherwise valid external skills. YAML lists remain supported for `allowed-tools` and preserve exact runtime names. Exact portable spellings such as `WebFetch`, `WebSearch`, `Glob`, `Grep`, and `Read` map to DeerFlow's `web_fetch`, `web_search`, `glob`, `grep`, and `read_file` tools; lowercase or otherwise unknown scalar names remain unchanged so custom and MCP tools keep their exact runtime spelling. Parenthesized entries such as `Bash(tvly *)` are tokenized as one literal entry, including spaces, quoted text, and escaped parentheses; such scoped declarations remain literal compatibility metadata and do not authorize or restrict commands — DeerFlow's Agent configuration and authorization, not tool arguments, decide what may run.

Disabling a skill also removes it from the sandbox filesystem view, so shell commands and structured file tools follow the same enabled state. Local, Docker/AIO, hostPath provisioner, and newly created E2B sandboxes source `/mnt/skills` from enabled-only projections that update when public, custom, legacy, or managed integration skills are toggled, edited, created, deleted, or installed. Structured `read_file` calls (including line ranges and read-before-write checks) use the sandbox provider's mount mapping, so the user identity captured when the sandbox was acquired remains authoritative. Managed integration packages remain shared, while their projected filesystem visibility follows each user's enabled state. Multi-worker Gateways re-read on-disk enable state while rebuilding user projections, so a toggle handled by one worker is honored by another worker's next sandbox acquire. Existing E2B sandboxes retain their creation-time snapshot until they are recreated. PVC-backed provisioner skills keep their configured PVC snapshot/layout for now; dynamic PVC materialization is tracked separately.

Chat-specific skill views used by an Agent's skill allowlist verify copied file
contents before sandbox reuse. Edited instructions, missing or injected files,
and changed links are repaired from the canonical skills on the next acquire;
inode and timestamp drift on shared storage does not force a rebuild. Integrity
checks read the projected files, so larger packages increase acquire-time read I/O.

Skill projection manifest saves preserve the original error or interruption even if temporary-file cleanup or its logging also fails. Manifest files retain their private filesystem permissions.

```
# Paths inside the sandbox container
/mnt/skills/public
├── research/SKILL.md
├── report-generation/SKILL.md
├── slide-creation/SKILL.md
├── web-page/SKILL.md
└── image-generation/SKILL.md

/mnt/skills/custom
└── your-custom-skill/SKILL.md      ← yours

/mnt/skills/integrations
└── lark-cli/lark-doc/SKILL.md      ← managed, read-only
```

The built-in `image-generation` skill supports Gemini, MiniMax, and
OpenAI-compatible Images APIs. Select the latter with
`IMAGE_GENERATION_PROVIDER=openai`, then configure
`IMAGE_GENERATION_API_KEY`, `IMAGE_GENERATION_BASE_URL`, and
`IMAGE_GENERATION_MODEL`. For a containerized sandbox or an explicitly enabled
local host shell, expose these variables through `sandbox.environment`; sandbox
commands intentionally do not inherit API keys from the Gateway process.
The local provider uses the resolved configuration values unchanged, and
request-scoped secrets override operator values. Local bash output and command
errors redact credential values while leaving benign settings such as model
names and base URLs readable.

For MiniMax, set `MINIMAX_API_KEY`. The default remains `image-01`. To use H3
for generation and reference-image edits, set `MINIMAX_IMAGE_MODEL=MiniMax-H3-Image`.
See the [MiniMax image settings](skills/public/image-generation/SKILL.md#minimax).

For `LocalSandboxProvider`, this is a managed tool-path boundary rather than host filesystem isolation. Explicit per-Agent skill policies are accepted only while host bash is disabled (the default), because a host subprocess can address canonical paths without using the provider's virtual-path mappings. Use Docker/AIO, the Kubernetes provisioner, or E2B when the filesystem boundary must remain enforceable alongside shell access.

When the local sandbox uses PowerShell, mapped host-path spaces and shell metacharacters are escaped for the caller's quoting context; wildcard expansion is preserved. The public `bash` tool's existing workspace prefix uses `&&` and POSIX path quoting: it requires PowerShell 7 for that separator and does not support workspace paths containing apostrophes. These workspace-prefix limitations are separate from virtual-path mapping.

On Windows, the local sandbox's `cmd.exe` fallback decodes builtin output using
the console output code page, including UTF-8 after `chcp 65001`, independently
of Python's UTF-8 mode. If no console page is available, it uses the system OEM
page, with ANSI as a last resort. Native programs can choose a different output
encoding; configure those programs to match the console page when needed.

Managed integrations install shared read-only skill packs without mixing them
into custom skills. The Lark/Feishu CLI integration is available under
`Capability Center → Plugins → Lark / Feishu`; an administrator installs or
upgrades the official `lark-*` pack once under
`{DEER_FLOW_HOME}/integrations/skills/lark-cli`, and every user discovers that
same pack with an independent enabled state. Each user's app configuration and
OAuth data remain isolated under
`{DEER_FLOW_HOME}/users/{user_id}/integrations/lark-cli/{config,data}`. These
secret directories are restricted to `0700`, regular credential files to
`0600`, and symlinks are rejected.
On Windows, waiting for another process's integration file lock retries for up
to 15 minutes; other file-lock errors are reported immediately.

HartMesh's web client (`frontend-hm/`) offers no page for this integration; the
Gateway's `/api/integrations/lark` routes remain. In a client with the page:
after installation, users can click **Connect Lark** to open a browser
authorization link; no terminal authorization is required. The same UI can
request additional permission domains such as Calendar, Docs, or Drive, or a
specific OAuth scope reported by `lark-cli`. A cheap status refresh only
inspects the local credential tree, so the UI reports **Credentials configured
(not live-verified)** until an explicit browser completion performs live token
verification. The action then remains **Reconnect Lark** so users can replace
or extend authorization. If an agent hits missing Lark authorization during a
conversation, the managed `lark-shared` guidance points the user back to the
same plugin configuration with `/workspace/capabilities?tab=plugins&plugin=lark`.

Browser authorization continues across polling timeouts; repeated polls share
the same attempt, including when Gateway runs multiple workers. Starting a new
flow or changing the app cancels the previous attempt. If DeerFlow cannot
confirm the outcome of a finished attempt, restart authorization for a new link.

Once configured, **Change Lark app** lets a user point their DeerFlow account at
a different Lark/Feishu app without a reinstall — either by pasting an existing
app's App ID / App Secret or by re-registering an app in the browser. Switching
is per-user (it never touches another user's credentials), validates the new
credentials through the official CLI's live tenant-token probe before replacing
the active app, and revokes/removes the previous app's OAuth tokens. A rejected
credential change does not supersede an in-progress setup or authorization flow.
The previous OAuth data is cleared before the CLI stores the replacement app,
so the new file-backed keychain secret remains available during reconnection.
DeerFlow then immediately opens browser authorization for the newly bound app so
the switch ends in a usable connection.

Installing the Lark skill pack resolves the latest official `larksuite/cli`
release from GitHub and downloads that version's skills at install time, so the
Gateway needs outbound internet access for that step (it falls back to a
bottom-line pinned version if the release lookup fails). The settings page shows
the installed version and, when available, the newest published version so an
admin can reinstall to upgrade. Air-gapped deployments can pre-stage the archive
and point `DEER_FLOW_LARK_CLI_SKILLS_ARCHIVE` at the local file. Integrity does
not depend on a pinned archive byte hash (GitHub does not guarantee stable
source-archive bytes); instead the download is restricted to the official GitHub
host, every archive member passes structural safety guards, and a content hash
of the effective installed skill tree (including DeerFlow's injected shared
guidance) is recorded so content changes are auditable across reinstalls.

When `sandbox.use` selects the AIO provider, the same install also downloads the
official Linux amd64 and arm64 CLI release archives, verifies their published
SHA-256 checksums, safely extracts one executable per architecture, and mounts
the resulting runtime read-only at `/mnt/integrations/lark-cli/runtime`. An
architecture-selecting launcher in that mount makes `lark-cli` available in the
sandbox `PATH`. Air-gapped AIO deployments can pre-stage a symlink-free runtime
tree containing `bin/lark-cli` plus both `linux-{amd64,arm64}/lark-cli` files and
set `DEER_FLOW_LARK_CLI_SANDBOX_RUNTIME_DIR` to that directory.

> **Sandbox trust boundary:** the browser never receives the Lark app secret, but
> agent conversations run `lark-cli` inside the sandbox, so the per-user
> credential directories are mounted into it: `config` (holding the long-lived
> `appSecret`) is mounted **read-only**, its otherwise empty `config/locks`
> subdirectory is over-mounted writable for `lark-cli` coordination files, and
> `data` (refreshable OAuth tokens) is writable. The credential-bearing config
> and data mounts remain *readable* by any process the agent runs there, so code
> reached via prompt injection in a tool result could read them. Treat the
> sandbox as inside the Lark credential trust boundary until the sidecar
> credential-broker follow-up removes these mounts from sandbox execution.

For remote/Kubernetes deployments (the provisioner backend), the sandbox
`lark-cli` runtime can instead be supplied by an optional init container that
copies the binaries into a shared `emptyDir` — no install-time GitHub download and
no hostPath/PVC runtime mount. Publish the image under
[`docker/lark-cli-init`](docker/lark-cli-init/README.md) and set
`LARK_CLI_INIT_IMAGE` on the provisioner (with the Helm chart,
`provisioner.larkCliInitImage` / `provisioner.larkCliBrokerImage`); it stays off
(legacy behavior) when unset. The Lark integration status
(`GET /api/integrations/lark/status`) reports `sandbox_runtime_mode`,
`sandbox_runtime_probed`, and `sandbox_runtime_ready`.
`sandbox_runtime_probed` marks whether runtime readiness was actually
evaluated; responses from older backends may omit the flag, in which case the
Settings mutation cache keeps the last probed runtime fields instead of
overwriting them with an unevaluated fallback — so the Settings UI shows
whether `lark-cli` will actually be present in the sandbox at chat time, rather
than a green status hiding a later `command not found`.

The optional [Lark CLI broker image](docker/lark-cli-broker/README.md) bundles
its required Python helper modules, so the sidecar runs without a separate
DeerFlow harness installation.

In Lark broker mode, AIO's fresh Bash runs close inherited pipe stdin. Persistent
terminal commands keep their input; the shim ignores terminal stdin. Explicit
pipelines, heredocs, and file redirections still supply input normally, and the
shim forwards that input only after EOF. A stdin idle timeout aborts without
executing the command, and broker execution logs omit argument values. See the
[broker image guide](docker/lark-cli-broker/README.md) for timeout settings and
image rebuild requirements.

If a trusted operator manages the configured skills directory through an external mount such as MinIO, NFS, or CSI, an administrator can call `POST /api/skills/reload` after changing files. This invalidates skill prompt caches in the handling Gateway process, waits up to the bounded refresh timeout, and then advances a durable reset marker (`.extensions_config.json.skills-cache-reset.json`) in the writable config directory. Every Gateway worker or Pod mounting that directory notices the marker within about a second of its next prompt build and rescans the latest files, so one call reaches every replica sharing the volume; the response reports `scope: shared_config`, or `scope: process` when no extensions config path is available. Running tasks are unchanged. Skill installs, edits, deletions, rollbacks and enable/disable toggles made through the API publish the same marker, so a change made on one replica takes effect on the others without a restart. A loader-level filesystem failure returns a generic server error and preserves the last successfully loaded process cache rather than publishing an empty catalog. Replicas with independent filesystems are not covered. Direct mount writes bypass the validation, SkillScan, and history applied by DeerFlow's install/edit APIs, so only operator-controlled systems should have write access.

Skill installs and agent-managed skill edits run through **SkillScan**, a native deterministic safety scanner before the LLM-based skill scanner. Phase 1 runs offline with no Semgrep/OpenGrep dependency, blocks high-confidence `CRITICAL` findings such as private keys or shell execution, and passes warning findings to the LLM scanner for contextual review. Code files (anything under `scripts/`, a script suffix such as `.py`, `.sh`, or `.js`, or an extensionless file starting with `#!`) that are not NUL-free UTF-8 text raise a warning and are still analyzed over a lossy decode, so a single stray byte cannot hide them from `CRITICAL` checks. The moderation adapter normalizes both plain-text model responses and LangChain Responses API text blocks before parsing the required JSON decision. Python instance-client exfiltration checks follow a minimal same-scope evidence chain: a simple name bound to a known client constructor, optional name-to-name aliases, and an actual outbound method or context-manager use supported by that constructor. Constructor roots must be proven imports; bare canonical-looking names are not inferred as modules. Nested scopes do not inherit client handles and inherit only constructor import aliases that are never rebound in the enclosing scope. Comprehensions, walrus-bearing statements, annotations, complex binding targets, unsupported operations, and ambiguous branch flows produce no finding from this signal; skipped constructs conservatively invalidate every name they may bind so stale client state cannot create a finding. A deterministic work budget or recursion limit reached by this best-effort analysis does not discard findings already collected for the file. Set `skill_scan.enabled: false` in `config.yaml` to disable only the deterministic analyzers; safe archive extraction and the LLM scanner still run.

Windows scripts (`.bat`, `.cmd`, `.ps1`, `.psm1`, `.js`, `.jse`, `.vbs`, `.vbe`, `.wsf`), HTML applications (`.hta`), and scriptlets (`.sct`) count as code even outside `scripts/`, regardless of filename case. They receive both SkillScan analysis and the installer's executable-code policy.
SkillScan warns about remote downloads piped into common shells, including `env` launchers, sudo, interpreter paths, and shell line continuations. It distinguishes environment dumps from `env` commands, including assignments and GNU split-string escapes. Shell parsing and split expansion are bounded; reaching a limit preserves critical findings already detected. Pipes to non-shell tools such as `jq` and `tee` do not trigger this warning.

SkillScan treats HTTP/HTTPS scheme spellings and HTTP hostnames case-insensitively and recognizes bracketed IPv6
loopback (`[::1]`) hosts as local. Raw brackets in the URL's userinfo make it count as outbound for
exfiltration checks. External IPv6 endpoints still trigger network findings,
and cloud-metadata hostname detection is case-insensitive.

SkillScan recognizes unquoted integer model-usage counters such as `total_tokens` and `input_tokens` in skill examples as measurements. Benchmark token statistics and signed deltas are also recognized; credential fields and other string values remain subject to secret detection.

For Python credential mappings, SkillScan checks literal values while treating ordinary dictionary keys as labels. A mapping such as `tokens = {"access_token": os.getenv("ACCESS_TOKEN")}` does not report a hardcoded credential. Keys matching a recognized cloud or API token format are still checked as embedded credentials.

SkillScan blocks embedded legacy and modern `sk-` API tokens, including OpenAI project, service-account, and admin keys and Anthropic keys, even in Bearer headers without a secret assignment. Token bodies may contain `-` and `_`; finding evidence is fully redacted. Placeholder examples do not suppress detection of later credentials in the same file. Scheduled-task notification summaries also redact these key formats before sending them to external IM platforms.

DeerFlow also ships with **skill-reviewer**, a public skill for read-only skill quality review. It uses the built-in `review_skill_package` tool to inspect installed skills, local packages, archives, or pasted `SKILL.md` content without activating the target skill, binding its secrets, executing its scripts, or installing it. The tool returns a compact, tag-neutralized JSON payload to the model context and keeps the full raw review payload in the tool artifact for programmatic consumers. The deterministic review core reuses DeerFlow parsing and SkillScan facts, emits versioned JSON contracts under `contracts/skill_review/`, and can be run from the backend CLI:

```bash
cd backend
uv run python -m deerflow.skills.review.cli ../skills/public/data-analysis --format text --fail-on error --fail-on-incomplete
```

Public-skill CI waivers are exact, expiring exceptions in `.github/skill-review-waivers.v1.json`. Because only the trusted base manifest can suppress a finding, a file-changing pull request can be preauthorized safely by first merging a manifest-only change that lists the reviewed future full-file SHA-256 in `preapproved_file_sha256s`; the file change can then land in a later pull request.

Tools follow the same philosophy. DeerFlow comes with a core toolset — web search, web fetch, rendered web capture, file operations, bash execution — and supports custom tools via MCP servers and Python functions. The bundled DDG, Brave, Tavily, SearXNG, and Serper search providers accept an optional `time_range` of `day`, `week`, `month`, or `year`; omitting it preserves existing search behavior. For DDG recency searches, DeerFlow excludes DDGS backends that ignore time limits. Swap anything. Add anything. SearXNG web and image results drop result, image, thumbnail and source URLs that point at private, loopback, link-local or metadata addresses (no DNS lookup is made), so they never reach the model or the browser as links.

For DDG web search and DDG image search, `max_results` in `config.yaml` can be a positive integer or an environment-variable reference such as `max_results: $DDG_MAX_RESULTS` with `DDG_MAX_RESULTS=5`. The configured value takes precedence over the tool call's `max_results` argument. Invalid values (for example, `abc`, an empty string, or `3.5`), zero, and negative counts produce a warning and fall back to the default of 5 results. DDG, Brave, and Serper image search share one result-URL screen that omits non-HTTP(S), localhost, cloud-metadata hostnames, and non-public address literals, including multicast and IPv6 spellings embedding private IPv4 addresses. The screen does not resolve DNS; downloaders must validate the resolved address when connecting. A result with neither a safe full image URL nor a safe thumbnail is omitted.

Image result screening also recognizes Unicode hostname separators (`。`, `．`,
`｡`) as dots, matching IDNA client normalization before classifying local/private
hosts. Accepted result URLs retain their original spelling.

DDG image search reports timeouts, rate limits, and setup failures as search errors, and the AI reads the fixed image-search-unavailable sentence for them. A returned empty result set, or one with no safe image address, is nothing found: an empty `results` list, not an error. The SDK's `No results found.` exception remains a search error because it can also hide an unfinished backend request; this conservatively includes SDK exceptions from genuinely empty searches whose completion cannot be confirmed.

Stdio MCP servers can set `cwd` in `extensions_config.json` when their entrypoint
or data files depend on a specific working directory. The setting applies to
both discovery and tool calls; see [MCP configuration](backend/docs/MCP_SERVER.md#stdio-working-directory).
Omitted, `null`, or empty values keep the default working directories.

Tavily `web_search` also accepts optional `include_domains` and `exclude_domains`
lists in its `config.yaml` tool entry to control search sources. Non-empty
`include_domains` uses Tavily's `filter` mode to restrict results to those domains.
These are deployment settings; the model still supplies only `query` and optional
`time_range`. Omitted filters preserve the existing SDK request; an explicit
empty list is forwarded and imposes no restriction of that kind. See the
[tool configuration example](backend/docs/CONFIGURATION.md#tools).

Serper web and image search can use another Serper-compatible provider through
`SERPER_BASE_URL` and that provider's `SERPER_API_KEY`. Each tool can instead set
its own `base_url` and `api_key` in `config.yaml`; each request reads them from
one configuration snapshot. Use an absolute HTTP(S) base URL with a host,
without `/search`, `/images`, a query string or a fragment. An invalid override
fails the call before HTTP (logged as `misconfigured base_url`); blank environment values keep
Serper's default unless a tool overrides them. See
[Serper endpoints](backend/docs/CONFIGURATION.md#serper-endpoints) for precedence
and how the provider receives the API key.

Serper `web_search` supports deployment-level `include_domains` and
`exclude_domains` too. It checks returned URL hosts (including subdomains), with
exclusion taking precedence. Filters can return fewer results, including zero;
there are no refill requests. This selects sources, not factual accuracy or a
global URL-access policy. The model arguments and image search are unchanged.
See [Serper configuration](backend/docs/CONFIGURATION.md#serper-source-filters)
for validation and query-length limits.

Serper web and image search support opt-in transient recovery with
`max_retries: 1` (default `0`, maximum `3`) in each tool's configuration.
`retry_budget_seconds` bounds retry scheduling; the whole call, retries included,
also ends at the tool's call limit (20 seconds, or its `timeout`), which cancels an
active request. A call that runs out of retries or time is an ordinary failure.
Extra requests may consume quota or incur cost. See
[Serper retries](backend/docs/CONFIGURATION.md#serper-retries).

When using Tavily for `web_fetch`, extracted pages without a title use their URL
as the heading; their content remains available to the agent.
For providers that use the shared Readability extractor, Readability.js is
optional. DeerFlow caches an unavailable Node.js toolchain or failed process
launch and uses the existing Python fallback for later fetches instead of
repeatedly starting a missing toolchain. A non-zero extraction exit falls back
only for that document, because malformed or oversized input can fail while
the toolchain remains healthy. The fallback keeps resolved article links in
the returned Markdown.
Chat tool-step titles accept leading blank lines and up to three spaces before
a page's first H1 heading. Indented code, including mixed spaces and tabs, is
not used as a title; the tool step falls back to the URL.
Tavily search and fetch each read `api_key` from their own tool entry in
`config.yaml`, falling back to `TAVILY_API_KEY` when omitted. Fetch does not
reuse the search entry's key, so search can use a different provider. If you
previously configured a shared Tavily key only under `web_search`, also set it
under `web_fetch` or use `TAVILY_API_KEY` for both.

For news-focused research, select **Webz.io News Search** in `make setup`, or
replace the `web_search` tool's `use` with
`deerflow.community.webz.tools:web_search_tool` and set `WEBZ_API_KEY`.
An explicit tool `api_key` takes precedence over the environment variable.
An explicit call's `max_results` overrides the configured default; omission
uses configuration or 5 (clamped to 1–100). Invalid configured counts, including
booleans and fractional numbers, fall back to 5. Results include the matching
passage, title, URL, publication date, and source metadata. The chat search step
displays source titles and links, including after reloading a conversation, and
skips malformed source entries without losing valid links. `returned_results`
counts the returned page, not all matching news articles. Malformed entries are
skipped with a warning while valid entries are retained; invalid responses or
pages with no valid entries return an error. Empty result lists remain valid. The tool accepts
language, country, source-domain, sentiment, category, and publication-date
filters. Its `time_range` maps to a UTC lower date bound of 1, 7, 30, or 365
days; an explicit `published_from` overrides that bound. Webz searches recent
news rather than the general web: date filters cannot extend the provider's
[documented 30-day coverage](https://docs.webz.io/docs/webz/news-search-api-response-format).

#### Exporting Custom Skills

Administrators can export their own custom skills from **Capability Center → Skills → My skills → View details → Export**. Review the file list and declared environment requirements, then choose **Download .skill**. The archive contains the currently saved skill, including supporting files and empty directories; disabled skills can also be exported. If the skill changes after preview, refresh the file list before downloading. Import the archive on another DeerFlow instance with **Install .skill**; existing-name conflicts and normal installation security checks still apply.

Account settings, conversations and history outside the skill folder are excluded. Files inside the folder are preserved unchanged, including any credentials an author placed there; filename notices are advisory. Configure dependencies and credentials on the destination. Linked folders/files, hard links, unsupported executable binaries, nested `SKILL.md` files and nonportable paths cannot be exported. Export supports hosts with descriptor-relative no-follow filesystem APIs (Linux/macOS); unsupported hosts fail explicitly. Limits: 4096 ZIP entries, 64 MiB per file, 100 MiB total content/archive and 1 MiB frontmatter. YAML aliases and excessively complex declarations are not supported. Ordinary script executable semantics are preserved on POSIX import, without restoring special permissions. See [the export API contract](backend/docs/API.md#export-a-custom-skill).

#### Claude Code Integration

The `claude-to-deerflow` skill lets you interact with a running DeerFlow instance directly from [Claude Code](https://docs.anthropic.com/en/docs/claude-code). Send research tasks, check status, manage threads — all without leaving the terminal.

**Install the skill**:

```bash
npx skills add https://github.com/bytedance/deer-flow --skill claude-to-deerflow
```

Then make sure DeerFlow is running (default at `http://localhost:2026`) and use the `/claude-to-deerflow` command in Claude Code.

**What you can do**:
- Send messages to DeerFlow and get streaming responses
- Choose execution modes: flash (fast), standard, pro (planning), ultra (sub-agents)
- Check DeerFlow health, list models/skills/agents
- Manage threads and conversation history
- Upload files for analysis

**Environment variables** (optional, for custom endpoints):

```bash
DEERFLOW_URL=http://localhost:2026            # Unified proxy base URL
DEERFLOW_GATEWAY_URL=http://localhost:2026    # Gateway API
DEERFLOW_LANGGRAPH_URL=http://localhost:2026/api/langgraph  # LangGraph API
```

See [`skills/public/claude-to-deerflow/SKILL.md`](skills/public/claude-to-deerflow/SKILL.md) for the full API reference.

### Private Knowledge Retrieval (RAGFlow)

Answers can cite retrieved RAGFlow evidence with clickable knowledge citations.
Click a citation, or an entry in the answer's knowledge sources list, to see the
original retrieved excerpt, dataset and document names, and page numbers when
RAGFlow supplies them. These are retrieval-time snapshots retained with the
conversation, including sources forwarded by ordinary `task` subagents; they
remain inspectable after reloading the conversation. An excerpt is not a live
copy of the full document: changes in RAGFlow do not rewrite past evidence.
Missing source records are shown as unavailable rather than turned into guessed
links. Source snapshots do not add a knowledge-management page or expose the
RAGFlow API key. Durable batch exports and standalone Markdown files do not
carry these interactive conversation source records.
Ordinary document-title links in a Sources section open the same evidence as
inline citations. When a tool-output budget applies, only complete evidence
entries that fit remain citable; omitted sources are reported rather than
retaining a source record for a cut-off excerpt.

DeerFlow can optionally connect to a tenant-scoped RAGFlow deployment. The
`knowledge_search` Agent tool resolves the configured dataset scope, groups
datasets by embedding model, and retrieves those groups in parallel so mixed
embedding models do not cause a provider error. Dataset IDs and API keys are
never exposed to the model. The optional `list_knowledge_bases` tool returns
names only.

Main and custom-agent chats can optionally expose a page-local, icon-only
**Knowledge** selector beside the mode control. Its persistent highlight
indicates that knowledge retrieval is active; the neutral state means retrieval
is off. Set `knowledge_base.scope_selection_enabled: true` in `config.yaml`
while using the built-in RAGFlow `knowledge_search` provider to allow all
permitted datasets, selected datasets/files, or no retrieval for a turn. The
same config flag controls both chat types; when disabled, neither composer
shows the selector or submits a scope. The choice resets to the custom agent’s saved default (or all when unbound)
when the page is refreshed or another conversation is opened; each sent human message keeps
an immutable scope snapshot for replay and history. The Gateway validates
every snapshot, intersects it with the operator's dataset allowlist, propagates
the execution-only scope to native and durable subagents, and removes it from
model inputs and external traces. Client-supplied internal runtime controls
and credentials are also stripped from run context before execution or
checkpoint persistence. Idempotent retries accept both canonical snapshots and
legacy raw run inputs, preserving retry compatibility across upgrades.
Custom agents can save a **Default knowledge** selection from **Agents → Agent
settings**, including optional file filters or retrieval off. Selecting all
knowledge bases clears the binding. The same `knowledge_scope` field is available
on agent create/update APIs and in the agent's stored configuration; omitted
updates preserve it and `null` clears it. It is a default, not an authorization
boundary: an explicit per-message selection overrides it, and the operator's
allowlist still applies at retrieval time. Gateway runs without a message scope
(including scheduled and channel turns) use and snapshot the saved default even
when the composer selector is hidden. Regenerate/resume retain the original
turn's scope, including legacy unscoped turns, rather than picking up later
configuration changes. Unknown or unavailable selections never broaden retrieval.
Idempotent retries keep the original run and scope when a default is added,
changed, or cleared, including unscoped runs accepted before this feature.
This default applies to Gateway-hosted custom-agent turns; direct harness/client
integrations continue to supply their own execution scope.

In Agent settings, **Tool access** can inherit every configured tool group,
allow selected groups, or disable all groups. Saved groups stay visible and
removable while the catalog loads or fails to load. A saved group is marked
unavailable only when a successful catalog load confirms it is missing.
Saving a selection that removes `knowledge` also clears the saved default
knowledge selection. The in-chat `update_agent` tool applies the same rule
when it changes the tool groups to a list without `knowledge`, so later
Gateway turns do not inherit an unusable scope. `PUT /api/agents/{name}` also
clears this inherited default on such a change when `knowledge_scope` is
omitted; an explicitly supplied scope or `null` still takes precedence.
Unrelated updates, unchanged groups, and inheriting all tool groups preserve
the default. When enabling knowledge access for an agent that
previously lacked it, save the tool access first, then reopen settings to
choose its default knowledge bases.

The `knowledge_base` block is provider-neutral and only controls whether the
knowledge capability and selector are enabled. RAGFlow connection, dataset
allowlist, and retrieval parameters (`base_url`, `api_key`, `datasets`,
`page_size`, thresholds, and output limits) must be configured on the
`tools[].name: knowledge_search` entry; they are never read from
`knowledge_base`.
Custom-agent chat requests carry the selected agent name as both `assistant_id`
and `context.agent_name`, so Gateway scope admission and runtime agent loading
use the same identity. Main chat requests use `lead_agent`; both identities are
admitted only when the shared configuration enables the RAGFlow provider.
When answering a pending clarification, an explicitly submitted current
selector snapshot wins; clients that omit it inherit the prior turn's accepted
scope. Edit-and-regenerate follows the same fallback, and the file catalog is
loaded only after a dataset is switched from all files to selected files.
This release does not add an independent Knowledge item to the workspace
sidebar or a DeerFlow knowledge-management page; create, upload, parse, and
delete datasets and documents directly in RAGFlow.

Each message can still select up to 1000 documents. When more than 100 documents are selected from a single dataset, DeerFlow validates them in batches of at most 100 while preserving the complete selection. If any batch contains an inaccessible or non-searchable document, retrieval is rejected.

Advanced deployments can enable pluggable authorization with `authorization.enabled` in `config.yaml`. A configured `AuthorizationProvider` filters denied tools before they reach the model or deferred-tool catalog, then the same provider is checked again before every business-tool execution through the existing guardrail middleware. Gateway `threads:*` and `runs:*` route permissions are derived from the same provider, while existing owner checks and admin-only management gates remain in force. Every HTTP route that starts or enables a future Agent run requires `runs:create`: this includes the stateless `POST /api/runs/stream` and `POST /api/runs/wait` endpoints plus scheduled-task create, update, resume, and manual-trigger mutations. Scheduled-task mutations retain their existing `threads:write` requirement, and the stateless routes separately enforce ownership when the optional thread ID is supplied in the request body. A generated `tool_search` may bypass the second tool check only when it fronts the current build's already-filtered deferred catalog. Model access follows the same provider: the Gateway `models` list is filtered per principal, `model:use` is enforced on model detail requests and again when the runtime resolves the agent's model, and a denied default model falls back to the first remaining candidate that also passes `model:use`. The built-in RBAC provider supports per-role `tools`, `routes`, `models`, `skills`, and `sandbox` allow/deny policies and validates that `default_role` names a configured role; authorization is disabled by default. Custom roles declared in the provider's `roles` mapping become reachable by assigning them to a user through the admin API (`GET /api/v1/admin/users`, `PATCH /api/v1/admin/users/{id}`; admin-only, last-admin demotion protected) — a declared role nobody holds grants nothing. See `config.example.yaml` and the [authorization RFC](docs/plans/2026-07-10-pluggable-authorization-rfc.md).

Administrators can revoke a disabled account's admin role while keeping it disabled,
or assign a non-admin role and re-enable it in the same account update. The last
enabled administrator remains protected against demotion and disabling.

Follow-up suggestions also check `model:use` before calling the selected model, including the default model when no name is supplied. A denied model returns HTTP 403 without an LLM call; authorization-provider failures follow the configured `fail_closed` policy.

For vision-capable agents, `view_image` and the subsequent model-context image read also require `sandbox:execute`. Allowing the tool name alone does not grant image-file access; a role denied sandbox execution cannot reread previously recorded image metadata after its permissions change. External run input and thread-state updates cannot set `viewed_images` or `thread_data`; when a saved image is read from a host copy, its path must resolve to the current user's thread and the recorded virtual image path.
Each model request includes at most four recently viewed images and 28 MiB of base64 image data. Images excluded by these limits are reported as omitted; the agent can call `view_image` again to bring one back into context.

Advanced deployments can also extend the agent runtime itself by declaring `AgentMiddleware` classes under `extensions.middlewares` in `config.yaml` or `extensions_config.json`. Each entry is a `module.path:ClassName` string (zero-argument constructor) or an object `{class, kwargs, apply_to}` whose `kwargs` are passed to the constructor. Optional `apply_to` selects `both` (default), `lead`, or `subagent`; legacy strings still apply to both chains. `kwargs` values must be JSON types (object, array, string, number, boolean, or null); YAML dates and timestamps are coerced to ISO strings so they match JSON. DeerFlow loads the selected configured entries into the lead-agent and subagent pipelines after their built-in runtime middlewares and loop/token guards, but before the terminal-response/safety/clarification tail, so enterprise forks can add domain guardrails, tool-call governance, or observability hooks without patching the built-in middleware builders. Missing packages, invalid classes, broken modules, and constructor errors fail loudly at agent creation. Treat `config.yaml` and `extensions_config.json` as trusted operator-controlled files: middleware paths are code execution, just like custom tool, model, sandbox, guardrail, MCP server, and MCP interceptor declarations. Gateway skill/MCP toggle endpoints preserve this field but do not expose an API write path for `extensions.middlewares`. Entries excluded from a chain are not imported or constructed there. Invalid scope values fail configuration validation, and selected entries retain their relative order. Packaged extensions continue to use their existing `AgentScope` contract.

For packaged and configurable runtime integrations, use DeerFlow's extension manager.
It accepts a Python package requirement, a public HTTPS Git URL, or a local directory, installs the
package into the backend's dedicated `extensions` dependency group, updates
`backend/uv.lock`, and adds an enabled entry to the startup-only top-level `plugins:` list
in `config.yaml`:

```bash
# PyPI — pin a version for a reproducible deployment
make extension-install SOURCE="deerflow-extension-acme==1.2.3"

# Public HTTPS Git — pin an immutable commit
make extension-install \
  SOURCE="git+https://github.com/acme/deerflow-extension-acme.git@0123456789abcdef0123456789abcdef01234567"

# Local package — an absolute path avoids Make's backend-relative working directory
make extension-install SOURCE="$PWD/examples/deerflow-extension-example"

make extension-list
make extension-upgrade SOURCE="$PWD/examples/deerflow-extension-example"
make extension-disable NAME=acme
make extension-enable NAME=acme
make extension-remove NAME=acme
```

Installation is interactive because package installation can execute Python build hooks,
and the loaded extension later runs with Gateway privileges. For an already-reviewed
source, automation can acknowledge that boundary explicitly with
`cd backend && uv run --frozen --no-group extensions deerflow extensions install <source> --yes`.
The manager requires uv 0.8.0 or newer; the provided Docker images pin uv 0.11.1.
The other direct
commands are `deerflow extensions upgrade SOURCE`, `list`, `enable NAME`, `disable NAME`, and `remove NAME`;
`NAME` may be the extension name, Python distribution, or `module:install` value. Do not
put credentials in a source URL — a URL carrying embedded userinfo or a credential-looking
query parameter is rejected before uv runs. Remote Git sources must use public HTTPS; SSH
Git URLs are rejected because the stock Docker builder does not forward host SSH
credentials. Installing from a loopback URL is allowed for local tooling but warns, because
`127.0.0.1` recorded in the lock is a different machine inside the Docker builder.

For scripts, `deerflow extensions list --json` returns a JSON array in configuration
order, with `name`, `package`, `entry_point`, `enabled`, and `required` fields. An
unspecified package is `"-"`; an empty inventory is `[]`. Private plugin configuration
and source metadata are excluded. The default `list` output remains a table.
For example, from `backend/`, check that `demo` is configured as enabled and required:

```bash
inventory=$(uv run --frozen --no-group extensions deerflow extensions list --json) || exit 1
printf '%s\n' "$inventory" |
  jq -e 'any(.[]; .name == "demo" and .enabled == true and .required == true)'
```

This reports configured state without executing plugins or changing files; it does
not verify package installation or successful Gateway loading. Configuration errors
exit non-zero with diagnostics on stderr and no inventory on stdout.

A managed package declares exactly one standard PEP 621 entry point:

```toml
[project.entry-points."deerflow.extensions"]
acme = "acme_deerflow_extension:install"
```

That callable uses the standalone `deerflow-extension-api` contract and can register several
contribution kinds: isolated middleware at semantic lead/subagent model or tool positions,
lead and subagent task-lifecycle hooks, observers for DeerFlow-owned model calls that are
not wrapped by middleware model-call hooks (goal, memory, title, and summarization),
Gateway-lifetime services, and eager FastAPI HTTP routers. The contract package has no
framework dependencies; extensions must declare FastAPI, LangChain, LangGraph, or other
libraries they import.
Cancelled subagents report `aborted` to task-lifecycle hooks after stream cleanup;
synchronous timeouts remain failures, and background hard timeouts retain their
failure outcome.
The [fetched-content screening example](examples/deerflow-extension-jev-screening/README.md)
contributes one such middleware at the visible tool position. After operator opt-in it
classifies the sanitized text a remote tool result shows the model, PII-redacted when
`pii_redaction` is enabled, and adds an advisory warning through a lifecycle state
update; it imports only the extension contract.

Extensions may opt into owner-scoped completed-run evidence and safe updates to
existing user-custom skills through `host_access` in operator-controlled
`config.yaml`. These optional APIs stage an immutable candidate, check its exact
contents, and publish with version conflict detection and crash recovery. They
do **not** implement a learning/evolution plugin. Automatic changes are limited to
the body and description of `SKILL.md`; changing permissions, supporting files,
or enabled state is out of scope. The host contract requires `deerflow-extension-api==0.2.7`. See [Skill evolution host API](docs/skill-evolution-host.md)
for deployment requirements, grants, recovery, and the plugin integration flow.
Once an owner is enrolled, use the Gateway for skill management: standalone SDK
processes without its durable mutation runtime refuse enrolled skill access,
including custom-skill YAML diagnostics. Gateway diagnostics recover pending
publications before scanning.
Skill discovery preserves user scope when the caller uses the default configuration.
Admin operation lists return `next_cursor: null` at the end of pagination.
Keyed resume retries preserve the original run's evidence origin and agent identity.
This host slice follows up the [Skill Self-Evolution RFC](https://github.com/bytedance/deer-flow/issues/1865)
and the bilingual [Plugin Host APIs RFC](https://github.com/bytedance/deer-flow/issues/5539).

Full-stack contributions can additionally provide browser pages, conversation actions,
authenticated backend operations and model tools through the
[plugin APIs](docs/full-stack-plugins.md). The independent
[bookmarks example](examples/deerflow-extension-bookmarks/README.md) demonstrates
one package with persistent user data, its own sidebar page and a read-only search tool.
Model tools can opt into separate structured artifacts with
`response_format="content_and_artifact"` and `PluginToolResult` (extension-api
0.2.6). Artifact object keys must be strings at every depth. Existing tools keep
their JSON text output. The
[local retrieval example](examples/deerflow-extension-retrieval/README.md)
demonstrates bounded, read-only results and checkpoint replay without an external
knowledge service; artifacts do not automatically enable citations. It also appears
in the extension catalog with localized installation-guide metadata.
Reopening a bookmark resolves the conversation's current agent through the host, so
custom-agent conversations retain their original chat entry point, including older bookmarks.
The [child-history inventory](docs/guide/subagents.md#inspect-one-threads-child-history) reads a consistent SQLite snapshot for a single thread.
The independent [Agent teams example](examples/deerflow-extension-agent-teams/README.md)
lets full Custom Agents collaborate through native `@` mentions, shared messages and
asynchronous peer requests, with a separate team page and persistent member conversations.
An operator can configure SQLite or PostgreSQL for the team store. A PostgreSQL
schema admits one active team service and keeps artifacts and job receipts owner-scoped.
Capability Center lists the example with localized installation information even before it is installed.
Installation and activation remain deployment-controlled; Capability Center shows plugin
information and status. Browser code runs as trusted same-origin code.
The browser API and inline `BrowserModule.code` transport are experimental. The
plugin guide describes an additive path to manifests and packaged static resources.

DeerFlow allocates a task-scoped extension store only for middleware, lifecycle, or
system-model observation. Services receive app-scoped runtime dependencies after Gateway
persistence is ready and stop in reverse order after active runs drain. The optional
`ExtensionRuntimeDeps.run_evidence_reader` is a stable, read-only interface for audit,
evaluation, synchronization, and observability services: it discovers changed runs with an
opaque resumable cursor, pages a known run's persisted events with `after_seq`, and reads the
authoritative run status separately from event evidence. A database-backed run store keeps
the discovery cursor valid across Gateway restarts; the memory run store provides the same
ordering only for the current process lifetime. Event metadata is secret-redacted at this
boundary, but event content is returned unchanged. Both payloads are detached snapshots,
so modifying nested values cannot change the host's stored evidence. The production
Gateway supplies an
app-scoped, cross-user reader to trusted operator extensions; an embedded host may bind the
same adapter to one user. Changed-run pages contain creations and changes to retained rows,
not deletion tombstones; consumers that reconcile deletions must poll status for known runs
and treat a missing result as absent. Extensions still execute with Gateway privileges and
retain the legacy `session_factory`, so the reader is an API-stability and
least-accidental-privilege boundary, not a sandbox for untrusted Python packages. Extension HTTP
routers are mounted after every host route; definite shadows and routes entering the
host's authentication- or CSRF-exempt paths are rejected with attributed diagnostics,
while unrelated routers continue to load. Because the host's public paths are a reserved
prefix list that extensions cannot enter, **every contributed endpoint requires an
authenticated session** — there is currently no way for an extension to expose an
unauthenticated route, so inbound provider webhooks and public status endpoints are out of
scope for this release. Within that, an extension distinguishes an ordinary user from an
administrator through `deerflow_extension_api.auth`: `resolve_principal(request)` returns
the caller, `require_admin(request)` raises `PermissionError` for anyone else and fails
closed when identity cannot be determined. Extensions receive a projection — user id, admin
flag, internal flag, roles — never the host's auth context. Router startup/shutdown hooks,
custom lifespans, Mounts, and WebSocket routes are not accepted; lifetime resources belong in
`ExtensionService`, and WebSocket contributions require a future host-owned
authentication/Origin wrapper. Lifecycle and system-model callbacks use the Gateway's
canonical notification loop, including subagents on isolated loops.

User-facing extension routes can call
`deerflow_extension_api.require_run_evidence_reader(request)` (extension API 0.2.2+).
The Gateway requires authenticated `runs:read` permission and fixes the reader's scope
to that user, including administrators and internal callers. Caller-supplied IDs cannot
change that scope. Invisible and missing runs return the same result; changed-run cursors
cannot be reused directly across users. The optional `resolve_run_evidence_reader(request)`
returns `None` when the host does not support the capability; the required helper raises
`NotImplementedError` instead. Denied access raises `PermissionError`. Routes should map
these exceptions to HTTP 503 and 403 respectively; resolver failures never fall back to
the global service reader.

Extension services can optionally receive a [host model invoker](backend/docs/extension-model-invocation.md)
(extension API 0.2.4+). Operators explicitly map allowed logical roles under
`plugins[].host_access.model_invocation`; the host handles credentials, concurrency,
  timeouts, and schema-validated output. Admission is bounded; timed-out provider work
keeps its concurrency slot until completion, and schema validation runs in terminable
child processes. A provider's own cancellation becomes `ModelInvocationFailed`,
while cancellation of the calling extension task still propagates normally.
Without a grant the capability is `None`.

Plugin order is deterministic, per-plugin configuration is passed to `install()`, and
`required: true` makes load failure abort startup; otherwise failures are reported and
skipped. `enabled: false` skips resolution and import. The manager preserves the extension's
private `config` when toggling it and writes `name`, `package`, `use`, `enabled`, and
`required` metadata for managed installs. Installs are recorded `required: false` so a
later broken extension is reported rather than blocking Gateway startup; pass
`extensions install <source> --required` when the package's absence should abort startup
instead. Plugins load once when the Gateway app is
constructed, so install, enable, disable, remove, and manual `plugins:` edits all require a
Gateway restart. Because this imports Python code, `plugins:` is intentionally unavailable
through the API-writable `extensions_config.json`.

Management commands bootstrap the checkout environment without the extension group via
`uv run --frozen --no-group extensions`. Frozen mode lets `disable` and `remove` start even
when an installed extension's remote source or managed snapshot has become unavailable,
while a fresh checkout can still create the non-extension environment from the existing lock. The
manager itself owns the subsequent locked dependency transaction.
Mutations for one checkout are serialized through a process lock.
Failed extension operations restore dependency files and configuration atomically with
their original file permissions, preserving access for a Gateway that reads them through
group permissions.
The initial manager surface is create/remove rather than in-place upgrade: to change an
installed source, save
its private `plugins[].config`, remove it, reinstall the new pin, and restore that config.

Local-directory installs are copied into
`backend/extensions/sources/<normalized-distribution>/`; this deployable snapshot, rather
than the original directory, is recorded in the lock. Git metadata, virtual environments,
bytecode caches, symbolic links, and likely credential files are not accepted as snapshot
content. Review what you install anyway: filtering accidental files does not sandbox an
extension, its build backend, or its runtime code.

Local `make dev`/`make start`, Docker development, and the production Gateway image all
consume the same `backend/pyproject.toml` and `backend/uv.lock`. Local and Docker-dev
launchers perform a locked sync before starting; the production image performs that sync
during its build and includes managed local snapshots in the build context. Gateway runtime
commands then use the already-created environment without resolving or installing packages.
Local and Docker-development pre-start syncs may download missing locked artifacts. A
production deployment instead downloads them only during the explicit install or image
build; starting the resulting production Gateway container never resolves or installs
extensions from the network. A local wheel or `file://` Git URL is rejected because it
would not exist in the Docker build context; pass a source directory to create a managed
snapshot instead. Because environment configuration (such as a `UV_FIND_LINKS` wheelhouse)
can still resolve a plain package name to a local wheel, the manager audits every new lock
before enabling the extension: any local reference the stock image build cannot reproduce
rolls back the entire install or removal.
Rebuild with `make up` after changing the managed extension set. See
`config.example.yaml` and the
[reference extension](examples/deerflow-extension-example/) for a complete example.

Follow-up questions above the chat composer use your selected interface language unless you explicitly ask for another response language.

You can send bracketed text such as `[topic]` or `[source]` in a chat message.
If a line matches a known unfinished suggestion, the composer asks you to
replace the placeholder before sending.

Gateway-generated follow-up suggestions now normalize both plain-string model output and block/list-style rich content before parsing the JSON array response, so provider-specific content wrappers do not silently drop suggestions. Follow-up suggestions and input polishing skip content blocks with non-string types, preserving the surrounding text instead of failing the request

Visible-content detection (`has_visible_content`, shared by the empty-response, terminal-response and model-length middlewares) and the subagent dispatch snapshot (`ParentContextSnapshot.from_state`) probe content-block types by equality rather than set membership, so a provider-emitted block with an unhashable type such as `type: []` degrades to a skipped block — keeping the surrounding history — instead of raising TypeError out of the middleware chain

Backend response cleanup preserves unrelated tag names such as `<think-tank>` and `<think:note>` in follow-up suggestions and polished drafts; only the exact `<think>` name (optionally followed by attributes) starts a reasoning block. Self-closing `<think/>` and `<think />` tags are empty reasoning blocks and leave the following answer intact. Delimiters inside quoted attributes, such as `<think note=">"/>`, also leave the following answer intact.

Click or tap an empty part of the message box to focus the draft, including when a slash skill is selected.

If you press Stop before a reply begins, the conversation offers Ask again under
your message. Reloading a stopped New chat restores the text as a draft.
When you activate Stop with the keyboard, focus returns to the message box
after the reply stops so you can continue typing.
If a send fails while you are typing a new draft, the message box puts the
failed message first and keeps the new text below it.

The Web UI composer can polish draft input before sending. The rewrite runs as a short Gateway LLM request using the `input_polish` model configuration, keeps slash skill prefixes such as `/data-analysis`, and only replaces the local draft after the user clicks the polish button; it does not create a thread run or persist a message.

Input polishing, follow-up suggestions, background project-file summaries, the
LLM skill scanner, thread title generation, the `/goal` evaluator, and manual
context compaction (`/compact`) construct their model providers off the
Gateway event loop, so local credential reads do not stall unrelated
requests.

When the agent asks for clarification, the Web UI shows the structured response card but keeps the normal composer available. Users can complete the card or send a free-form chat message to bypass it; that message closes the latest pending clarification and becomes the agent's next input. Accompanying answer text stays outside the execution steps panel, and answering the request keeps previously completed text in the conversation while the agent continues.

When you open a conversation, the Web UI tries again after an interrupted connection while loading its details and history, and reads its messages again after a 502, 503 or 504. If it still cannot load the conversation, **Reload conversation** tries again.

Unsent Web UI composer drafts survive page reloads and switching between conversations within the same browser tab. Drafts are isolated by user, agent, and conversation, include the selected skill and explicit conversation references, and are cleared once a send is accepted. Project documents already attached to the thread also survive reloads; browser-local uploads and quoted message excerpts are not persisted.

The composer's paperclip button opens the local file chooser directly; the `@` button opens the reference picker for skills, project files, conversations, and plugins.

If an attachment upload reports `success: false`, the Web UI stops the send even when the HTTP response is 200. The upload error is shown and the composer keeps its draft and attachments for correction or retry. Files already accepted by a partially successful upload remain on the server; this does not roll them back.

Document conversion reads the live PDF-converter setting and parses documents in a background worker, keeping configuration-file checks off the Gateway event loop.

The Web UI composer supports `@` references at the cursor or through the `@` button. Search enabled skills, documents in the current project, and other conversations in a grouped picker; selected references appear inline alongside the draft text and can be removed with normal editing. Multiple skills can be selected in one message (up to 16 unique skills); selecting a checked skill again removes it, with each selection checked against the current user registry and agent allowlist. Project files are attached only after ingestion succeeds; conversation references require the `read_conversation` capability and retain its per-run limit. If capability discovery fails, saved conversation references remain intact and sending waits for a successful retry. Polishing preserves complete reference labels when instructions are reordered. The file group also offers local uploads. `/goal`, `/compact`, and legacy `/skill-name` input remain supported.

After picking an inline reference, typing continues immediately after it. Moving the cursor keeps the position you chose, including when editing text beside a reference.

By default, the web composer supports browser dictation when the browser exposes the Web Speech API. In that mode, the microphone button transcribes speech into the local draft only; DeerFlow receives only the transcribed text, while audio handling is delegated to the browser or operating system speech-recognition service according to that environment's policy. Users can review or edit the text before sending. Dictation keeps words separated when browsers trim transcript segments, preserves Chinese and Japanese joins, and attaches leading punctuation and percent signs without adding spaces.

Operators can configure an OpenAI-compatible speech-to-text service under `voice_input`. In an eligible signed-in workspace composer, the user records audio and the Gateway sends it to that service for transcription. The result stays in the draft for review. The endpoint and credential remain on the Gateway.

New business chats open directly on the composer. Developer workspaces also
show a short product description.

Interrupted first-turn runs still persist a fallback conversation title, so stopping a streaming response does not leave the thread as "Untitled" after refresh.

Updating a subgraph checkpoint's title through the state API keeps the root conversation's title unchanged.

Streaming Markdown responses animate only newly arrived words; text that is already visible is not faded out and replayed when the next chunk extends the same block.

Checkboxes and radio buttons keep compact marks in the web interface, with pressable labels and larger targets on touch screens. Settings sections use the same target sizing. The sidebar exposes recent chats as a single list for assistive technology.

A red dot at your name in the sidebar means that something needs you: a
connection to repair, a Telegram bot to check or, for administrators, a chat app
that stopped, or the AI models. Choose your name to read what it is, then **Settings**.

Recent synth chats show the conversation title above the synth's name. A
colleague's conversation also shows their display name or sign-in address.

When Recent chats cannot load, it shows a message and a Try again button while
the existing background retries continue.

In the Web UI, completed assistant turns can be branched into a new main conversation. Automatically inherited branch titles use the next free language-neutral numeric suffix (`Title (2)`, then `Title (3)` for another sibling or a branch of the numbered conversation) so generated sibling titles remain distinct without persisting a locale-specific label; matching explicit or renamed sibling titles also reserve their displayed suffix even though they carry no generated sequence metadata. An explicit API title is preserved. Renaming a branch clears its generated sequence, so its next automatic branch starts from the renamed title at `(2)`. Recent chats also groups loaded branches directly beneath a loaded parent with subtle tree connectors. Missing parents, malformed or cyclic lineage, and branches in a different pinned state stay visible at the top level instead of being hidden or moved across the pinned boundary. The new thread starts from that turn's checkpoint and keeps the preceding replay checkpoint, so the branched response can be regenerated immediately. The latest response can also be regenerated after an interruption, even when its streamed partial text never reached a checkpoint. Stopping mid-answer retains the assistant text that was already streamed in the thread's message feed, so refreshing no longer discards visible progress; that partial text remains outside authoritative completed checkpoint state. Regenerating the latest response preserves the thread's current title, including a title you renamed manually after the original response. Legacy or imported histories without checkpoint parent links use a bounded chronological fallback; if no earlier replay checkpoint exists, branching still succeeds with the legacy single-checkpoint shape, while regeneration remains unavailable for that inherited response. Existing single-checkpoint branches are left unchanged rather than attempting an unsafe checkpoint copy. Because workspace files are not checkpointed, the branch only receives a best-effort copy of the current workspace when you branch from the latest turn; branching from an older turn keeps just the restored message history so the branch never inherits files that were created in a later part of the conversation.

Branches preserve the source conversation's valid agent selection. A branch of a legacy conversation with an invalid agent ID uses the lead agent instead.

A reply shows its elapsed time while it is being written. Stopped and interrupted
replies keep an explanation beside the partial answer. The latest reply offers
Copy and a More menu for asking again, editing your message and branching.
Use Show the steps to see the work behind an answer. Wide tables keep their
first column in view, and returned files have separate open and download controls.
A conversation that fails to load offers a reload action in place of the message box.
If an earlier page fails to load, try again above the messages you can already
read. Pin and unpin failures appear in the pressed menu row. A failed answer
stays beside its question with your choices and text preserved. The failure
message appears only after a refusal and the same control remains pressable.

While a response streams, reasoning-only messages stay in the processing panel, including Anthropic thinking blocks. Once answer content arrives alongside reasoning, it appears in an assistant bubble.

Literal `<think>` tags in fenced, indented, or inline code remain part of the answer and its copied text, rather than being moved into the reasoning disclosure. This includes fences opened on list-item lines: real reasoning after the code is still extracted. Unfinished inline code spans are preserved while streaming within a paragraph, but end at a blank line or an interrupting heading, list, thematic break or fence. Indented paragraph continuations do not start a code block.

Use the message toolbar to change your latest question and rerun it after a successful answer. Editing requires a single run that HartMesh can replace. After you answer a clarification card, use **Ask again** on the new answer or send a new question. Editing and asking again both drop references to other conversations. Attach them again in a new message if needed.

Editing restores the checkpoint before your question and submits the changed text as a new message. The earlier turn stays hidden while the edit runs and after it succeeds. Files, memory updates and external actions remain in place.

If the edited turn asks for sandbox network access, you can refresh the chat and answer the card on the replacement message. Approving or denying the request records your choice. A later message dismisses an unanswered card.
When the continued turn presents a file, its file card appears with the assistant's reply.

Web UI chat links percent-encode custom thread identifiers before placing them in route segments, so reserved URL characters such as `#` and `?` do not change which conversation is opened.

### Chat Archive

Deleting a chat from the sidebar requires confirmation showing its title. Deletion removes the conversation and its files and cannot be undone.

Use **Archive chat** in a recent chat's sidebar menu to hide completed work while keeping its messages, files, and original link. The success message offers **Undo**. Open **Chats → Archived** to find archived conversations and restore them individually; an open archived conversation also shows a restore button in its header. On the Chats page, **Search chats** finds matching titles across your accessible conversations, including older entries. Choose **More results** to continue through the matches. Each Chats row shows its day and has **More** actions to rename or delete the chat. Renaming preserves the activity date. Before deleting a chat, check whether any scheduled tasks still send their answers there. Returning from a chat with Back restores your search and place in the list. When message search is available, Chats also shows the speaker, time and highlighted match. Select a message to read the surrounding conversation, then choose **Open conversation** to continue there.

Archive and restore preserve the chat's activity time and pinned state. Archiving does not stop a running task or pause its schedules, and new activity does not automatically restore it. Use the existing Delete action when you intend to remove a conversation and its files.

### Session Goals

Use `/goal <completion condition>` to attach one active completion condition to the current thread. The goal is thread-scoped state, not a skill activation, so it stays active across turns until DeerFlow determines it has been satisfied or you clear it. The agent sees the active goal on every model call, so it keeps working toward it after context compaction removes the message that stated it.

Supported commands:

```text
/goal finish the implementation and make all tests pass
/goal              # show the active goal
/goal clear        # clear it
```

After each Gateway-backed run, DeerFlow evaluates the visible conversation, including the assistant's tool calls and shortened tool results, against the active goal with a non-thinking evaluator model. A successful tool result alone does not satisfy a goal, and when the assistant had to guess missing or ambiguous information the evaluator reports `needs_user_input`. The evaluator must return a typed blocker (`missing_evidence`, `needs_user_input`, `run_failed`, `external_wait`, or `goal_not_met_yet`) plus visible evidence. DeerFlow only injects a hidden continuation when the latest assistant turn is durably checkpointed, the blocker is `goal_not_met_yet`, the thread did not change during evaluation, and the no-progress breaker has not fired. The safety cap defaults to 8 hidden continuations, and repeated identical non-progress evaluations stop after 2 attempts. `/goal clear` and any user-authored new input win over queued continuations. When the evaluator considers the goal satisfied, DeerFlow clears it after the run successfully finalizes and publishes the updated thread state. The same checkpoint records the completion as `goal_outcome`, which stays until the next goal change. If required artifact delivery or its receipt persistence fails, the run reports an error and the goal remains active for a later retry; this does not start another hidden continuation.

Each automatic continuation and each new user message, including an image
without text, starts a new turn. A tool result alone cannot trigger the next
turn. The current turn needs its own saved, visible assistant reply. If a
reply ends before its tool calls finish streaming, those calls are discarded
and the Goal stays active without another automatic turn. Check earlier
results before asking the agent to continue.

The evaluator keeps recent work and the latest user request within a fixed evidence budget, using spare room to retain more of long user input.
If a normally completed evaluator response has an invalid verdict format, DeerFlow evaluates the same evidence once more unless you cancel or change the thread. Both calls are counted; a second failure stops automatic continuation without repeating the task or its tools.

For tool-using turns, successful operation results drive the no-progress count: changing only reply wording or a sandbox tool's UI explanation does not reset it, while newly observed work can keep it going. Text-only turns keep their reply-based check. An unmet goal still stops automatic continuation after a token or loop-detection hard stop, or when the run reaches its step limit, and stays active for a later user turn.

Regenerating an earlier response keeps the goal currently set for the chat and its used continuation budget. It does not restore a goal that was cleared or achieved. The earlier answer's completion record is removed when its historical checkpoint is replayed.

The Web UI shows the active goal above the composer, says why auto-continue stopped, and shows a "Goal met" notice after a goal is met. Editing the last message is off while a goal is set. The same command is available from the TUI and supported IM channels. In IM, `/goal` also says whether the goal is in progress, why auto-continue stopped, or that it was met (until the next goal change), in the binding owner's web UI language (else `channel_connections.notification_locale`). In the Web UI and supported IM channels, setting `/goal <completion condition>` also starts a run with the condition as the task; status and clear commands only manage goal state. Setting or clearing a goal is rejected while that thread has a run in flight, including a run owned by another Gateway worker, so the goal checkpoint cannot branch away from an active run's checkpoint lineage. IM replies explain this rejection and ask you to wait for the task to finish; the goal stays unchanged and the rejected command is not retried automatically.

When your role lacks `runs:create`, the Web UI rejects a new task or `/goal <completion condition>` before preparing the thread or saving the goal, and keeps your draft for retry. Goal status, goal clearing, and `/compact` remain governed by their own endpoint permissions.

### Manual Context Compaction

Automatic and manual compaction process all selected history in chronological
chunks before replacing it. `summarization.trim_tokens_to_summarize` bounds raw
input per step; generated summaries use at most half to leave room for source.
Oversized summaries retain marked head/tail text; raw history is never clipped.
Native document titles, context and direct plain-text bodies are included in the
summary input. Binary documents and remote media are not decoded or fetched;
nested document blocks are not traversed.
A pass is limited to 64 chunks and leaves history unchanged on failure or limit
exhaustion. A limit breach starts a five-minute per-process cooldown for the
same thread/history window and policy, including rebuilt middleware. A larger
input budget or smaller source window permits an immediate retry. Model fallback
and SDK retries can add calls. See the
[summarization guide](backend/docs/summarization.md).

With `task_continuity.enabled`, `history_search` searches the current task's active
and compacted history. Its optional `role` accepts `user`, `assistant`, or `tool`
and filters before limiting results to eight distinct sources. Omitting `role` or
passing `null` preserves search across all roles. Repeated archives of one source
share one result slot.
Search excerpts contain at most 600 characters around the earliest locatable
matching occurrence that fits and include `excerpt_start` / `excerpt_end`, a
zero-based, half-open character range
in the original source. Oversized occurrences are skipped in favor of later fitting
matches. If no complete matching occurrence can be located within the excerpt,
the excerpt falls back to the source opening with
`excerpt_match=false`. Pass the start as the `offset` to
`history_read` to continue reading.
Use `history_read` to verify the original source;
historical user messages do not grant current authorization. See
[task continuity](docs/task-continuity.md).
When compaction finds no usable text or tool calls, the previous archive
remains available for history searches.

Automatic and manual compaction exclude old todo reminder messages from both the
summary input and retained context. The current todo list stays in thread state.
Manual thread-state updates and run input must send it as a list of objects with
string `content` and a `pending` / `in_progress` / `completed` status (a missing
status defaults to `pending`); another shape is rejected with HTTP 400, and an
already-stored entry of an unusable shape is ignored instead of failing the model
call.
In planning mode, if the original `write_todos` call is no longer visible,
DeerFlow adds a reminder using the latest task statuses before the next model
call. Skipped or failed compaction leaves the existing messages unchanged.
When loop detection, the run token budget, or a provider safety/output-length
limit stops a run, unfinished todos are retained for a later user run; todo
completion reminders do not restart model calls or tool execution after that stop.
Safety-stopped partial text is preserved; it does not trigger a Todo retry.
A provider safety or output-length stop applies to the response it ended: if an
unmet goal continues the run, later continuation turns still get todo reminders.

Optional `pii_redaction.enabled` redacts detected identifiers in user messages,
remote tool results, compaction input, reinjected summaries, configured
LLM title input, and the `/goal` evaluator's input. Memory admission,
including pre-compaction flushes, also redacts
detected identifiers in supported text/JSON content, parsed and invalid call arguments/error text,
provider-raw/legacy function calls and supported user-content provenance.
It is off by default; enabled deployments supply a secret for stable, keyed
value-derived placeholders. No token-to-raw mapping is persisted. Raw thread
text and local fallback titles remain available for display; memory redaction
copies messages without changing the caller's history or tool execution.
For SDK agents without a checkpointer, deeply nested JSON tool arguments do not
prevent memory admission, with PII redaction either enabled or disabled.
Structured JSON content blocks still use recursive redaction and remain depth-limited.
The hidden `/goal` continuation is redacted before it is stored.

The Web UI preserves persisted message order when merging history with live updates. Streaming steps around a persisted result inside the loaded history stay together, including steps that arrive after the result. Steps captured during compaction also remain visible before their persisted result when history has not refreshed and the UI has not rendered them yet. Reopening a conversation restores its artifact list, report download actions, todos and active goal from saved history, including in a fresh browser session.

Compaction keeps the current user request and summarizes older assistant/tool activity. When rescuing that request leaves an assistant/tool-only summary window, input trimming favors its most recent content. For mixed histories whose user-message anchor falls outside the trimming budget, compaction retains the existing final-message fallback. `summarization.trim_tokens_to_summarize` (4000 by default) controls trimming of the raw summary input; escaping and prompt formatting add overhead beyond that budget. Setting this option to `null` disables input trimming for the summary model; choose that only when the model can accept the full history being compacted.

If the same rendered summary prompt and model candidates recur, DeerFlow reuses the existing summary when the first candidate previously returned it unchanged. An unchanged fallback response is not cached, so reuse cannot prevent the primary model from being retried after an invocation failure. Cache failures fall back to normal generation. See [summarization telemetry](backend/docs/summarization.md#reuse-and-telemetry) for the summary result and reuse counters.

Use `/compact` in the Web UI composer to summarize older context for the current thread. DeerFlow keeps the full chat visible, but future model calls use the compacted summary plus recent messages. The command is ignored when there is not enough history to compact, and it is blocked while the thread has a run in flight, including when that run is owned by another Gateway worker. If a multi-worker reservation loses its lease, DeerFlow cancels the checkpoint writer before the replacing run proceeds and returns a retryable conflict after cleanup. Thread-title edits are serialized through the same state-write boundary and show a conflict without closing the rename dialog when a run is active.

Manual compaction also returns HTTP 409 when execution is pending or the checkpoint is unavailable, so it cannot confirm the thread is idle.

The chat header also shows a context-window gauge when the selected model has a positive `context_window` configured. It estimates the latest materialized checkpoint's message tokens and keeps the previous same-thread percentage visible while data refetches, independently of the cumulative token-usage setting.

When `token_budget.enabled` and `token_usage.enabled` are both enabled, each lead-agent run budget includes completed subagent usage, including the final batch. Hidden goal continuations share the budget; a new user run starts fresh.
If a subagent finishes after Steer, the original dispatch step receives its usage once. If context compaction removed that step, the latest assistant step carries the usage for the run budget.
The token budget counts separate accepted model calls even when their response message IDs repeat, without double-counting repeated observations or later subagent-usage increments.

### Sub-Agents

In a signed-in web conversation with a synth, you can ask it to run up to
50 checks on its own files and tell it what to do with the results. Open the
Batches panel to see progress, read individual results or cancel the job. The
conversation is busy until the job ends. If checks run out of time, the panel
shows how many missed the deadline and the final reply uses the available results.
The requester sees whether they or the synth’s owner stopped the job. Checks run
in the conversation’s working folder. The final reply can use company connections
the owner enabled. If HartMesh restarts after the checks finish and before the
final reply is saved, the job stops and keeps the results. You can ask the synth
to use them in a new message.

Operators can enable jobs in the Compose bundle with `HARTMESH_BATCHES=on`.
The default is off. See the [batch guide](backend/docs/BATCH_CONTINUATION.md)
for limits, recovery and operator commands.

Web chats accept direct model choices such as “ask MODEL to handle this”, “use MODEL for this turn”, and “from now on use MODEL”; Chinese equivalents are supported too. A child choice leaves the main model unchanged, a one-turn choice leaves defaults unchanged, and a conversation choice uses the existing browser-local thread override without changing account preferences. Choices resolve against available configurations and optional `models[].aliases`; ambiguous names or scopes show a selection card before execution, while delegation still requires enabled subagents (Ultra mode).

When a sub-agent ends with `return_direct=True` tools, including tools contributed by extension middleware, their outputs are returned in tool-call order. A failed tool marks the task as failed while preserving the batch outputs.

If a model stream ends before the sub-agent finishes requesting tools,
the tools in that reply do not run. This includes dropped connections and
malformed events after tool data starts on guarded OpenAI-compatible
streams. A result marked `model_stream_interrupted`
is partial. If a subtask fails or times out, expand its card to read any
visible text captured before the interruption, even if the last step was
never saved. Check earlier actions before repeating work. An interrupted
batch item gets no automatic retry and cannot release dependent items. After a
conversation job stops, the job panel can show a preview of the partial
report. Choose **Export JSONL** to inspect the captured report and its
cited evidence. Ordinary durable batch results can also retain this
evidence when the Gateway shuts down while stream cleanup continues. The
worker must still own the item, and a person's cancellation takes precedence.

After its stream closes, a cancelled sub-agent keeps its execution slot until
sandbox cleanup and extension task-stop notifications finish under their existing
error and timeout policies. Repeated cancellation does not abandon this cleanup.
Task-stop reports an interrupted execution as aborted, preserving any completed,
failed or timed-out outcome already published before cancellation.

Ordinary `task` calls accept `context_mode="isolated"` (default) or
`context_mode="snapshot"`. Isolated tasks receive their delegated prompt as
before. Snapshot tasks also receive the parent's retained conversation and
compaction summary, captured at dispatch as historical background. This helps
handoffs that depend on earlier requirements or failed approaches, at the cost
of additional input tokens. Retained text, tool-call descriptions/results, and
JSON-serializable media input blocks are carried over. Binary or otherwise
unserializable media blocks become an explicit omission notice; surrounding
conversation remains available. Parent system prompts, hidden framework
messages (such as injected memory and todo reminders), reasoning blocks, tool
execution metadata, and pending tool calls are excluded. Tool-call descriptions
require a retained matching result, including calls alongside the current task.
Valid hidden user clarification responses remain part of the conversation. The child
keeps its own role, model, tools, and skill restrictions. Parent tool records
cannot satisfy child execution checks. Parent and child histories evolve
independently afterward; shared sandbox/filesystem behavior is unchanged.
Snapshot mode does not restore already-compacted messages or promise prompt
cache reuse. Durable `batch_task` items still require self-contained prompts.

Native document blocks are retained in snapshots. Their textual content, titles,
and context use the same reserved-tag and input-boundary neutralization as other
historical text; encoded media and URL sources are preserved without decoding.

For a manual, synthetic comparison of complete handoffs and snapshots, see the
[context snapshot evaluation](backend/scripts/benchmark/context_snapshot/README.md).

Custom Agents support an optional Unicode display name, including Chinese and
emoji. Open an agent's **Agent settings → Display name** to set it (up to 100
Unicode code points), or leave it blank to show the existing identifier. Control
characters and bidirectional formatting controls are rejected; ordinary multilingual
text and emoji are supported. Invisible-only names and invisible formatting
characters such as zero-width spaces are rejected. Invalid display names in
older or hand-edited storage fall back to the agent identifier when read;
a warning identifies the affected agent.
Re-bootstrapping preserves valid display names. The gallery,
chat header, and welcome page use this label; URLs and API calls continue to use
the stable English `name`. API callers can pass `display_name` to agent creation
or update requests; an omitted update preserves it and `null` clears it. The
same optional field is supported in the agent's `config.yaml`.

The new-Agent page confirms creation only after the latest `setup_agent` call
succeeds and the persisted Agent can be read back. A tool failure or an
unconfirmed write keeps the draft visible and restores **Save agent** so the
operation can be retried instead of reporting a false success. Read-back results
from a superseded Save attempt cannot change a newer attempt or its feedback.

Saving an unrelated Agent setting preserves its existing thinking and reasoning
defaults, including while the model catalog is loading, unavailable, or missing
the configured model. Explicit reasoning edits are saved independently; choosing
a different known model clears defaults that the new model cannot support.
Saving a model switch waits until the selected model is available; unrelated
edits remain saveable without the catalog. Incompatible saved reasoning values
are shown explicitly so they can be replaced with Inherit or a supported value.

Custom Agents migrated to `agent_storage.backend: db` remain editable through
Agent settings and `update_agent` while the importer retains their old files
for rollback. See [Agent Storage](backend/docs/CONFIGURATION.md#agent-storage)
for the migration procedure.

Custom Agents can also be moved between DeerFlow users or deployments from the
Agents gallery. **Export Agent** downloads a versioned
`*.deerflow-agent.json` package containing the portable definition and
`SOUL.md`; **Import Agent** validates that package and lets the receiving user
choose a local name. Invalid packages show validation messages so you can correct
the package and retry. Imports never overwrite an existing agent. Packages carry
model, tool/MCP, skill, knowledge, sub-agent, reasoning, and memory-policy
settings, but deliberately exclude memory contents, conversations, credentials,
and operator-owned GitHub bindings.

Sub-agents are an optimization, not the default response to a complex request.

After Stop interrupts a delegated task before it returns a reply, the next user
turn marks that earlier task as cancelled in the agent's durable context so it
can retry. Existing replies are preserved. Older replies without status metadata
may still appear in progress; their outcome is not inferred from their text.
The durable delegation ledger distinguishes calls by run and provider tool-call
ID, so a later user turn can reuse an ID without replacing earlier work or
losing that turn's per-run delegation count.

The lead agent can spawn sub-agents on the fly — each with its own scoped context, tools, and termination conditions — when delegation has clear net benefit from real parallel latency, specialist capability, or context isolation. It keeps interdependent scopes and overlapping side effects out of parallel dispatch; a bounded sequential chain can still run in one sub-agent when specialist or context-isolation benefit clearly wins. The lead uses the fewest useful sub-agents and re-evaluates later batches instead of fanning out solely because a task is large or multi-step. Sub-agents report back structured results, and the lead agent verifies and synthesizes them into a coherent output. Deterministic tool receipts cover both direct tool messages and state-updating `Command` results such as delegated `task` responses; when the receipt ledger reaches its context budget, it retains the newest actions and their original receipt IDs. Operators can disable this provenance layer with `verification.receipts_enabled: false`. Their configured skills are resolved from the same user-scoped catalog as the lead agent, so user-owned custom skills remain available without exposing another user's version. Their internal AI and tool messages stay scoped to the delegated graph instead of entering the parent chat stream. Reloaded thread history enforces the same boundary: callback-captured sub-agent AI responses remain available in run-event diagnostics but are excluded from the parent transcript, while the parent `task` result remains attached to its subtask card. Long-running sub-agents compact older history when summarization is enabled and re-inject the summary as guarded, hidden durable context before continuing, so recent assistant/tool activity remains grounded in the task. Their system instructions, including the role and report contract, survive compaction; if only those instructions and the current request would be summarized, compaction is skipped. Provider/model request failures are reported as failed sub-agent tasks rather than successful results, so the lead agent and Web UI can react to them correctly. Concurrent parent runs also receive independent server-side sub-agent execution IDs, so a provider that reuses a tool-call ID cannot make one run poll, cancel, or clean up another run's background task. Collapsed sub-agent cards show the effective model and, when the provider returns usage metadata, a cumulative token total that updates after each completed sub-agent LLM call and persists after a reload. When token usage tracking is enabled, completed sub-agent usage is attributed back to the dispatching step from that run's terminal tool-message metadata rather than a process-global provider-ID cache.

When expanded sub-agent cards load persisted steps, delayed history responses
fill missing timeline entries without replacing complete steps already received
from the live stream with truncated previews.

Sub-agent cards keep unrecognized structured task statuses in progress. Accompanying
result text does not turn an unknown status into success or failure.

Cancelled or timed-out background sub-agent executions retain provider-reported token usage from completed model calls, including responses received before their next progress update. Final usage delivery to the parent run does not count earlier progress snapshots twice.

For `tests_passed:go test ./...`, packages marked `[no test files]` or `[no tests to run]` do not veto a passing summary from another package. Runs with only zero-test package summaries remain `UNVERIFIED`; failures still take precedence. Under `-v`, a record whose per-case lines are all `--- SKIP` also remains `UNVERIFIED`: Go exits 0 and prints the same `ok` banner, so nothing ran to pass. Non-verbose output cannot separate an all-skipped package from a passing one and stays trusted as recorded. This checks recorded execution evidence, not claim correctness.

For `tests_passed:cargo test`, a complete passing target summary can coexist with
empty unit, integration or documentation targets. Complete zero-pass successful
summaries do not veto that sibling evidence. All-empty or all-ignored runs and
bare `test result: ok` banners remain `UNVERIFIED`; incomplete zero-test summaries
are kept as vetoes, and failures still take precedence.

For `tests_passed:python -m unittest`, a complete `Ran N tests in ...s` / `OK`
summary must include at least one ordinary passing test. Skips and expected
failures do not count as passes. Successful runs with all-skipped,
all-expected-failure, empty or incomplete summaries remain `UNVERIFIED`;
nonzero exits, failures and unexpected successes still take precedence.

For `tests_passed:node --test`, complete TAP or spec counter summaries must
contain an actual pass and no failed or cancelled tests. Individual TAP `ok`
points do not prove the run passed. Empty, all-skipped, all-todo, incomplete or
inconsistent summaries remain `UNVERIFIED`; execution and shell-provenance
checks still apply. Summary detection uses the complete recorded tool output
before retaining a bounded diagnostic tail, so later TODO stacks or warnings
do not erase the test evidence. Complete, consistent Node counters take
precedence over incidental log text such as `12 passed` or `2 errors`;
independently shaped summaries from other runners still contribute evidence.
Pytest sibling summaries retain warning counts and the optional human-readable
duration suffix printed for runs lasting at least a minute, such as `(0:01:05)`.

`tests_passed` evidence pairs each command with its own result, even when a
provider reuses a tool-call id in a later response. Each run stays a separate
entry in execution order, so a later failing run is decisive and an earlier
run's output is never credited to another command.

For Maven and Gradle test acceptance, a `BUILD SUCCESS` / `BUILD SUCCESSFUL`
banner alone remains `UNVERIFIED`: builds can succeed without running tests.
Complete `Tests run: N, Failures: F, Errors: E, Skipped: S` or `N tests completed`
summaries establish a hold only when at least one test ran without a reported
failure. Zero-test or all-skipped modules do not supply positive evidence;
failures in any module take precedence over passing counts.

For file acceptance criteria, an empty regular file in the shared workspace can satisfy `file:<path> exists` and `file_written:<path>`, including on remote sandboxes. It fails `file:<path> non-empty` with a deterministic empty-file result.

To require CSV header columns, set a `task` or `batch_task` item's criterion to
`file:../outputs/report.csv csv-columns:["id","name"]`. The JSON array must contain
unique, nonempty, UTF-8-encodable column names. Names match exactly (case and
whitespace included), in any order; extra columns are allowed. Checks read only a bounded prefix and parse
the first comma-separated logical record, supporting double-quoted fields, doubled
quotes, embedded newlines, and an optional UTF-8 BOM. Data rows are not validated.
Empty files, missing required columns, malformed or invalid UTF-8 headers, and
empty or duplicate header names return `does not hold`. Headers over **50,000 bytes**, incomplete reads,
invalid criteria, unavailable workspace access, or exhausted read budgets return
`UNVERIFIED`. A large file can satisfy the check when its complete header fits the
budget. A definite syntax error within that header remains a checked negative
regardless of later data rows; truncated quoting remains `UNVERIFIED`.
Reads use the same authorized, scoped transport as JSON checks below:
50,001 bytes maximum; remote reads have a 5-second command timeout (10 seconds for
the provider call). Local reads and parsing share a cooperative 5-second deadline;
remote parsing has its own 5-second deadline starting after the read returns.
These checks do not interrupt an in-progress filesystem or parser call. Concurrent
writes are not an atomic snapshot. This does not validate data types, row counts,
or business meaning.

To request JSON syntax validation, explicitly set a `task` or `batch_task` item's
`acceptance_criteria` to `["file:../outputs/report.json json-valid"]`. Checks cover only
complete UTF-8 JSON files within the shared workspace, up to **50,000 bytes**.
Valid syntax returns `holds`; empty files, syntax errors, non-UTF-8 content, or
`NaN`/`Infinity` return `does not hold`. Oversize files, incomplete reads, out-of-scope
paths, or parser resource limits return `UNVERIFIED`.
Reads are capped at 50,001 bytes to detect oversize content. Remote results are checked
for a completion marker, the read exit code, and the probed size. Remote providers lacking
the required probe tools leave the result unverified rather than falling back to full-content
reads. Concurrent writes of the same size do not yield an atomic snapshot.
Ordinary asynchronous tasks and batches authorize sandbox access once per checklist,
including when a remote sandbox is already attached. Denial prevents file probes.
An ordinary task reports the file as `UNVERIFIED`. A batch denied before acquiring
a sandbox records no acceptance verdict. Direct synchronous local checks also
recheck permission before opening the file.
Remote probes report missing files only with a searchable ancestor and in-scope canonical path;
inaccessible directories remain `UNVERIFIED`. UTF-8 BOMs are rejected. Top-level scalars,
duplicate keys, and syntactically valid large numbers can pass, without validating schemas,
fields, or business semantics. Files ending in `.json` are not
checked automatically. This criterion standardizes verdicts, path boundaries, and read limits
instead of requiring ad hoc bash/Python checks, and makes insufficient evidence explicit.
Execution completion status and automatic retry policy are unchanged.

To require specific fields, use
`file:../outputs/grading.json json-keys:["summary","expectations"]` with
`task` or `batch_task`. Names must match top-level keys exactly, including
case and whitespace. A dot is part of the name. Extra keys and any values,
including `null`, are allowed. Missing keys and non-object roots return
`does not hold`. Supply a nonempty JSON array of unique, nonempty strings
that can be encoded as UTF-8. An invalid list returns `UNVERIFIED`.
Names containing control tags or input boundaries use JSON escapes in
the stored list so they still match literally. Keep the criterion within
500 characters after escaping. A longer file criterion or a path changed
by control-tag filtering stays unverified. The parser reserves whitespace
followed by `json-keys:`, `csv-columns:` or `markdown-headings:` inside file
criteria, so avoid these sequences in filenames. JSON key and Markdown
heading lists can span lines. Keep the CSV column list on one line.

Use `file:../outputs/report.md markdown-headings:["Executive Summary","Risks"]`
with `task` or `batch_task` to require Markdown headings. Supply a nonempty JSON
array of unique, nonempty strings. The check recognizes ATX headings with
one to six `#` markers, up to three leading spaces, and a space or tab after
the markers. It trims surrounding spaces, tabs and optional closing markers.
Names match exactly, including case, internal whitespace and literal inline
Markdown. Headings can appear at any level and in any order. The check skips
opening YAML frontmatter, fenced code blocks (including fences in lists)
and HTML blocks such as comments. It ignores Setext headings and section bodies.

The file must be valid UTF-8, may include a BOM, and must be read completely
within 50,000 bytes. Missing files, invalid UTF-8 or missing headings return
`does not hold`. Invalid lists, out-of-scope paths, oversized files, incomplete
reads and Markdown nesting limits leave headings `UNVERIFIED`. The verdict
leaves execution status and retry policy unchanged.

Each batch records which literal lists it supports at submission. Older
batches may have lost the original spelling. A JSON key or Markdown heading
requirement stays unverified if the batch predates support for that check.
Other checks still run.

Content-less sub-agent final messages report `No response generated` instead of the literal text `None`. A content-less provider-error fallback reports its structured error detail when available.

An ordinary `task` also receives a defensive snapshot of the dispatching run's current uploads. This lets eligible sub-agents use `list_uploaded_files` to find earlier-turn files without returning same-turn attachments as historical. Delayed or recovered `batch_task` workers leave this tool disabled because they have no valid turn-local upload boundary.

Embedded Python uploads use the same captured content for the saved document and its Markdown conversion, even if the caller's source changes during upload. Converted Markdown receives a free filename with a numeric suffix on collision, preserving user-authored Markdown and companions from earlier uploads. The upload response reports the actual companion filename.

历史上传发现支持稳定续页：`list_uploaded_files` 默认每页 20 项、最多 100 项，
将返回的 `next_cursor` 作为下一次调用的 `cursor`，保留相同过滤条件，直到末页不再
返回游标。目录元数据或调用上下文变化时会明确要求重新枚举；详情见
[文件上传文档](backend/docs/FILE_UPLOAD.md)。

Native subagent hard timeouts publish `TIMED_OUT` at the execution deadline while cleanup continues under supervision. Durable batch workers wait up to 60 seconds for cleanup before recording the published outcome and applying the configured retry policy. Unfinished executions retain capacity and sandbox leases until teardown finishes; keep work idempotent because retries may overlap late cleanup.

Durable `batch_task` workers use one app-owned plugin snapshot for tool assembly and execution. Recovered tasks adopt the new worker's plugin snapshot after a Gateway restart; plugin objects are never stored in durable task records.

Batch items can declare `depends_on` using other keys in the same batch. Ready
items run without waiting for unrelated work; waiting items consume no execution
slot. For a user-requested summary or delivery after background work, the optional
`continuation` argument registers one lead-Agent follow-up. The existing Goal
keeps ownership when active. See [batch dependencies and follow-up](backend/docs/BATCH_CONTINUATION.md)
for authorization, cancellation, recovery and result semantics.

If two manual retries read the same failed attempt, only one can restart it.
Check the latest result before sending another request. A new request can
retry a later failure. If a prerequisite fails, retry any blocked items
you still need in dependency order. A paused batch still needs a resume.
[Drain all batch writers](docs/guide/subagents.md#upgrading-batch-workers)
before installing interrupted-retry confirmation, even if migration 0067
is already present. Older Gateways can restart interrupted work without
confirmation. Also drain writers when moving to or from migration 0067.

When a source run fails or hits a hard stop, the Gateway attempts each batch
cancellation independently. A failed cancellation logs the batch and run IDs.

Ordinary `task` delegation and explicit durable `batch_task` execution share the startup-scoped `subagent_runtime` process capacity. Batch mode keeps large independent item sets in SQL with separate total, live, and running limits, restart recovery, bounded results, and a thread-scoped Web UI panel. The panel pages through bounded previews on demand and opens a selected item’s stored report and captured evidence for review. Citations open the matching saved excerpt without contacting the provider, and an open result refreshes until the item finishes and when the item list observes a later retry. Closed result dialogs do not fetch full details. Bulk stored results remain available through the owner-scoped JSONL export, while internal execution and authorization context never enters owner-facing responses. If the batch worker is later stopped or disabled, threads with persisted batches retain read-only item inspection and JSONL export; execution controls remain disabled until the worker is running again. See `config.example.yaml` and [the implementation contract](docs/plans/2026-08-24-subagent-batch-capacity-implementation.md) for limits and recovery semantics.

When the model provider is down, the items of a durable batch wait and try again
without using up an attempt. Three outages in a row pause the batch until someone
chooses **Resume**. Jobs in a synth conversation do not wait or pause this way. See
[When the model is unavailable](docs/guide/subagents.md#when-the-model-is-unavailable).

Queued requests finish removing their queue entry and returning any transferred
slot before cancellation propagates. The cleanup waits for the capacity lock
without its own deadline. Cancellation during timeout cleanup takes precedence
over the queue timeout.

While durable batch tools are available, a later owner turn can explicitly inspect selected results with `read_batch_result(batch_id, position=0, offset=0, max_chars=4000)`. The reader is restricted to the current user and thread, including in explicitly bound SDK graphs. It returns one window of a JSON document containing the stored report, execution/error state and separate acceptance criteria/verdict, without starting or waiting for work. Concatenate `content` windows before parsing: pass `next_offset` and the returned `revision` as `expected_revision` until `next_offset` is null. A changed item returns `restart_required`; discard prior windows and start at zero. Use `next_position` for a selected next item within `batch_status.total_items`. The maximum window is 8,192 characters; metadata shares the window budget, and JSON response framing adds overhead. `result_truncated` means storage already capped the report; continuation cannot recover discarded content. A succeeded item is not an accepted task, and unchecked criteria remain UNVERIFIED. No automatic result ingestion, waiting loop or UI change is added.

The complete escaped response also fits within 10,000 characters and the bound host's positive `tool_output` externalization/fallback limits, so normal budgeting preserves continuation JSON. Smaller limits can shorten a window; `budget_too_small` means the operator must raise the budget instead of retrying a zero-length page. Limits too small even for that error envelope cannot provide a usable structured response. Explicit SDK graphs with a custom output-budget middleware should supply the same `AppConfig` through `SubagentRuntime`; default graphs use default reader limits.

Offline acceptance: `cd backend && PYTHONPATH=. uv run --locked pytest tests/test_batch_result_reader.py -k 'real_submission_worker or sdk_factory_graph' -q`. This exercises real submission, deterministic worker completion, database reopen and registered graph consumption; external model execution is replaced by a fake model/executor.

Durable knowledge-research results also export nullable `result_artifact.knowledge_sources` snapshots. Each retained source pairs a citation ID in the stored report with the exact excerpt captured by `knowledge_search` or a delegated `task`, plus its RAGFlow dataset/document/chunk locator and pages. The existing authenticated `GET /api/threads/{thread_id}/subagent-batches/{batch_id}/results.jsonl` remains the entry point: find a report's `#knowledge-<id>` link in that row's `sources` by `id` to inspect the evidence after a Gateway restart or provider change. Compact item queries do not include these snapshots; clickable citations are available in the selected result dialog, not batch previews.

Browser review keeps at most 100 sources, with 16,000 characters per excerpt and bounded identifiers/names. Sources excluded by these read limits increase the displayed omission count; the persisted snapshot and JSONL export retain their original contents.

Snapshots preserve whole excerpts, not freshly fetched provider content. They inherit the 100-source/1,000,000-text-character forwarding limits; the serialized snapshot has a separate character budget equal to `subagent_batches.max_result_chars`, in addition to the report's existing budget. `knowledge_sources.omitted_count` reports referenced records omitted by forwarding, snapshot projection checks or snapshot budgeting; malformed or unsupported producer artifacts filtered before candidate selection are not counted. Report truncation limits selection to complete citations in the stored text. Old/plain results have no snapshot (`null`); no historical evidence is reconstructed. Gateway startup adds a nullable JSON column through migration `0033_batch_result_artifact`. Back up the database before migrating; downgrading drops evidence snapshots while preserving report text. Cancelled, failed and stale attempts do not publish evidence, and explicit retries clear previous snapshots.

Explicitly enabled nested `task` delegation propagates omitted opaque source IDs in its captured artifact. Each outer report filters and deduplicates those IDs, and independently captured evidence can restore an omitted source. The durable snapshot publishes only the final count. Legacy task artifacts without omission IDs cannot reconstruct earlier forwarding losses; unknown prose citations are not treated as captured evidence.

The ordinary batch worker runs jobs from personal conversations. A conversation
with a synth uses its own working folder and cannot submit
work to this worker. The assistant describes durable batch tools only when the
run can use them. At startup, the Gateway cancels unfinished jobs it recognizes
as bound to an agent, including when the ordinary worker is off. Completed
item results remain available in Batches. The panel shows unsupported jobs
read-only and lets the owner inspect or export their results.

The Gateway rechecks a durable batch's owner before dispatch, during execution,
and before checking output files. Disabled or missing accounts, a reduced role,
or an unavailable account check cancel the batch; a later promotion does not
expand its saved role. Unlike ordinary runs, batches enforce this demotion
check without `--end-running-work`. The account `disable` command cancels pending,
paused and active native batches, and enabling the account does not revive them.
Cancellation is cooperative. A cancelled item is reported as unconfirmed by the
account command (`execution_stop_confirmed: false`, exit 2) until every worker
that started it has stopped or can no longer be running. A worker that is gone
counts for its lease plus one minute. An item of a synth's job is confirmed when
the run that did it ends; if that run is lost, one minute after the job's time
limit. An item started by an older release counts for one hour and one minute if
that release cancelled it, or if it was cancelled before its lease had been over
for a minute. A worker that is still stopping keeps it unconfirmed. This says
nothing about external side effects.
Remote background MCP tasks are separate and must be cancelled at their server.

If an item's final lease expires after exhausting the retry budget, the batch reaches a terminal state once all items are terminal: `failed` when none succeeded, or `completed` when at least one succeeded. The item remains `failed` in both cases so partial results stay visible.

During orderly shutdown, a batch worker returns items it has not started
without spending an attempt. Once execution may have started, the normal
lease recovery and retry limits apply.

Paused batches also reconcile expired attempts after a worker exits. Retryable items remain queued without starting new work until you explicitly resume the batch; exhausted attempts become failed and can be retried individually.

**Retry** applies to the failure you see. If another tab already retried that item, the panel refreshes its result. For an interrupted reply, check any earlier actions before choosing **Review retry**. Starting over may repeat those actions. See [retrying a batch item](docs/guide/subagents.md#retrying-a-batch-item).

Direct `create_deerflow_agent(...)` integrations can own the same boundary explicitly instead of relying on Gateway startup. Construct one `SubagentRuntime` and share it across every graph in that application; its `max_running`, ordinary per-run total, bound `task` tool, and optional durable-batch tools then use the same caller-owned snapshot and execution controller. A runtime with a batch repository owns a worker and must be started before graph construction and stopped during application shutdown:

```python
from deerflow.agents import RuntimeFeatures, create_deerflow_agent
from deerflow.subagents import SubagentRuntime

runtime = SubagentRuntime.from_app_config(app_config, batch_repository=batch_repository)
async with runtime:
    graph = create_deerflow_agent(
        model,
        features=RuntimeFeatures(subagent=True),
        subagent_runtime=runtime,
    )
    # Serve or invoke graph while the durable worker is running.
```

`SubagentRuntime.stop()` waits for its owned batch service to finish before propagating caller cancellation, including repeated cancellation. This drain has no timeout; repository operations and child cleanup must terminate. If service shutdown also fails or is cancelled, the first caller cancellation is preserved with the service failure as its cause.

Gateway run finalization also retains ownership through caller cancellation: it finishes terminal persistence, stream completion, and resource cleanup before propagating the interruption. Backend I/O must terminate or enforce its own timeout. Gateway shutdown includes workers still finalizing after their terminal status commits; an expired shutdown drain budget is logged and does not cancel their outstanding writes.

Cancelled, replaced, failed or hard-stopped executions stop their owned bash processes before releasing the sandbox lease on AIO and POSIX LocalSandbox, including ordinary `nohup` children. Background services from successful earlier turns remain running. Cleanup tracks inherited execution markers and process groups; it is not a security boundary against scripts deliberately escaping that ownership. Windows LocalSandbox and third-party providers retain their existing behavior.

Terminal cleanup releases the run journal and its message-sequence callback even when diagnostic logs retain a checkpoint-inspection traceback.

The factory still does not load YAML or create SQL infrastructure: the caller supplies the config snapshot, repository, and lifecycle. Because it accepts a caller-owned `system_prompt`, direct integrations also own any model-visible wording about those limits; the default middleware enforces the runtime limits regardless. The factory does not mount the Gateway owner-scoped HTTP routes or Web UI, so direct applications must expose their own result API/UI if they need those surfaces. For ordinary delegation only, `SubagentRuntime(...)` needs no asynchronous startup.

Administrators can add, edit, disable, and delete reusable worker definitions from **Settings → Subagents**. The page is one of the technical screens, which `ui.profile: business` hides; the definitions go on working. An installation from `deploy/compose` hides them unless [its operator switches them on](deploy/compose/README.md#technical-screens). Built-in and `config.yaml` definitions remain visible there as read-only entries. The default Lead Agent can use every enabled runtime sub-agent; each page-created Custom Agent can instead allow all, none, or a selected set. That selection is enforced both in the model-visible directory and by the server-side `task` tool. Managed definitions are deployment-wide in this version and follow `agent_storage.backend`: atomic files for a local deployment or the shared application database for multiple instances.

Native workers support per-subagent `thinking_enabled` and `reasoning_effort` through YAML configuration and the managed-subagent API. Unconfigured workers keep the existing thinking-off request; the selected model's required-thinking policy, supported effort values and aliases still apply. These settings do not inherit the lead agent's thinking preferences.

For example, independent read-only research can run concurrently when the wall-clock savings outweigh duplicated discovery and synthesis cost, while a repository refactor with shared files and sequential test feedback remains with the lead agent. When `max_concurrent_subagents` is `1`, parallel and multi-batch routing guidance is disabled; delegation remains available only for material specialist or context-isolation benefit.

### Sandbox & File System

A direct AIO graph can keep a sandbox file between tool calls even without
a run owner. Closing the stream or ending the graph returns the client once
its tools and output writes finish. If the output folder or its tool storage
subfolder is a symbolic link, the Gateway keeps a limited result in the
conversation and skips recovery through the link.

Host-externalized tool outputs use the Gateway's normal file-creation umask.
Host and sandbox outputs use deterministic filenames hashed from the raw tool
call ID and output content. Missing, colliding, or oversized IDs cannot overwrite
different output or make the filename too long; identical output can reuse its path.
Host and remote sandbox persistence failures, including invalid Unicode during filename
hashing, use the configured inline fallback.

Mounted sandboxes running under another UID need read access through the shared
storage permissions. An unclean shutdown can leave `.tool-output-*.tmp` files in
`tool_output.storage_subdir` (default `.tool-results`) under thread outputs.
Remove leftovers during thread-data maintenance with all Gateway writers stopped,
or when deleting the corresponding inactive thread's data.

AIO runs commands from independent subagents concurrently, including Lark CLI
and skill commands with per-call environment variables. Commands within one
subagent stay ordered, and each environment-bearing call uses a fresh session.
Environment-bearing calls share a per-sandbox Bash admission limit, configured
by `sandbox.environment.AIO_BASH_MAX_SESSIONS` (positive integer, default `50`).
Excess calls wait without creating a session and can be cancelled while waiting;
the slot is retained through session cleanup. This pool is separate from
`MAX_SHELL_SESSIONS`. Docker reuse checks the persisted container environment;
K8s reuse checks the provisioner's Pod-reported Bash capacity. Upgrade the
provisioner with the Gateway: missing capacity metadata blocks admission.
Cancellation remains routed to the running command while scope release or
sandbox close waits for it to finish and clean up.
Scope release waits for in-flight execution and cleanup without a separate drain
deadline. Allow for the remaining command timeout (600 seconds by default), plus
session/transport/recovery/cleanup time when setting operator-facing release
budgets; the HTTP cleanup timeout does not bound the preceding lock wait.

With local host bash enabled, the path guard permits division in simple shell
arithmetic and recognized single-quoted Python, Node.js and Perl programs.
Variable-built paths remain checked even when the filename is numeric or a
glob precedes the slash. This is a best-effort guard; host filesystem isolation
requires an isolated sandbox provider.

Local `grep` reports file permission and I/O failures as errors rather than
successful empty or partial searches. Binary files and files that disappear
during scanning remain excluded.

AIO sandboxes recycle after an uncertain implicit-shell outcome or session
creation; a confirmed `hard_timeout` remains eligible for warm reuse. The Gateway
waits for all execution and upload holders to finish, including command-session
cleanup. An in-flight session creation alone does not trigger recycling or
interrupt a concurrent run. Before recycling, the Gateway records the container ID or Pod UID under
`{DEER_FLOW_HOME}/sandbox-quarantine`. These records survive failed stops and
Gateway restarts. Gateways sharing AIO containers must share this home in
addition to their ownership store. A new runtime instance can reuse the thread's
sandbox ID; an unverifiable generation fails closed against existing records.
Before recreating a quarantined ID, the Gateway retires its old records only
after the backend confirms that no container or Pod remains, while holding the
normal teardown fences. This also permits recovery when a runtime cannot report
a generation. If a partial deletion leaves a container or a Pod behind, the
Gateway inspects it independently of health checks and Service availability,
then retries cleanup only for a quarantined generation. A replacement generation
keeps its resources. A delete acknowledgement or failed health check is
insufficient to clear the records.
Recovery also clears leftover local proxy and network resources before recreation.

Lark broker provisioning requires confirmed capabilities. Probe failures cannot
select credential mounts or overwrite a known broker requirement. Update the
Gateway and provisioner together: the provisioner reports each Pod's actual
broker mode, and incompatible Pods are replaced through the normal ownership
fences before reuse. Lark commands use that admitted mode.
If an older provisioner omits a Pod's broker mode, the Gateway refuses reuse
with an explicit upgrade error and preserves the Pod. An omitted mode is not
evidence that the existing runtime needs replacement.
Capability probes share one request per provisioner and briefly back off after
failure. A Pod mode that contradicts the cache triggers a fresh observation
before replacement. Failed admission after creation uses ownership-fenced cleanup.
A create request whose lark provisioning mode conflicts with the provisioner's
current configuration is marked as a capability refresh; the Gateway drops its
cached observation so the next acquire re-probes instead of repeating the
failure until the cache entry expires.
On sandboxes without an attested broker mode, lark-cli
commands fail with an explicit unverified-mode error instead of running
against an unauthenticated profile.

Host-externalized tool outputs use the Gateway's normal file-creation permissions.
Restoring those outputs from shared blob storage applies the recovering Gateway's
creation policy too, including its umask and any inherited default ACL.
Host and sandbox outputs use deterministic filenames hashed from the raw tool
call ID and output content. Missing, colliding, or oversized IDs cannot overwrite
different output or make the filename too long; identical output can reuse its path.
Host and remote sandbox persistence failures, including invalid Unicode during filename
hashing, use the configured inline fallback.
`tool_output` character/count budgets, including per-tool overrides, require
non-negative integers; YAML booleans are rejected rather than treated as 0 or 1.
An explicit zero per-tool override disables externalization while preserving
any positive global fallback limit.
Structured JSON tool results follow these budgets, including results mixed with
media; externalization keeps the full JSON available through a file reference.
Superseded `write_file` payload elision is opt-in because enabling it rewrites
earlier model-request prefixes when later file actions supersede a write.
MindIE renders JSON tool results as escaped text, with configured tool exemptions
preserved. Enabled PII redaction scans nested JSON keys and values before rendering.
Mounted sandboxes running under another UID need read access through the shared
storage permissions. An unclean shutdown can leave `.tool-output-*.tmp` files in
`tool_output.storage_subdir` (default `.tool-results`) under thread outputs.
Remove leftovers during thread-data maintenance with all Gateway writers stopped,
or when deleting the corresponding inactive thread's data.

Workspace change summaries scan up to 2,000 files by default, in sorted order:
the workspace root first, then outputs. A workspace that alone reaches the limit
leaves outputs unscanned. When a scan is incomplete, files missing from that
partial snapshot are not reported as created or deleted. Changes to files
observed in both snapshots are still reported, and the summary is marked as
truncated; if no change can be established, no summary is recorded.

Output-delivery verification uses these same snapshots. When the pre-run scan
is truncated, genuinely new outputs can be omitted even if the post-run scan
sees them. If no output changes can be established, the run does not fail with
"Artifact delivery incomplete". If the pre-run scan was truncated, its persisted
`run.delivery` receipt records `verification_skipped: "truncated_pre_run_snapshot"`
instead of an output-verification verdict. This distinguishes an incomplete scan
from a complete scan with no produced outputs; it does not prove that no outputs
were produced. Outputs modified and observed in both snapshots still participate
in that check.

`E2BSandboxProvider` uses `wait` as its default overflow policy. It waits for
`acquire_timeout`, then fails the agent turn. DeerFlow does not retry the turn
automatically. Clients can use the structured error to schedule a retry.

Use `burst` with `burst_limit` to permit bounded extra VMs. The `wait` and
`reject` policies use only `replicas`. The `reject` policy can remove one warm
VM before it returns an error.

With in-memory ownership, `replicas` limits one Gateway process. With Redis
ownership, E2B shares one capacity Hash between workers using the same
`sandbox.ownership.key_prefix`; `replicas` (plus a configured burst) is then a
deployment-wide hard limit. Use one unique prefix and the same effective limit
per deployment. To change the limit, stop its Gateways, delete the capacity
Hash, and restart; mismatched workers fail closed.

The Hash counts remote VMs and in-flight creates, repairs interrupted creates
from E2B metadata, grace-protects stale inventory omissions, and blocks new
creates while Redis or initial inventory is unavailable. Run Redis with persistence, non-evicting memory, and HA.

E2B reconciliation renews active VMs with a positive timeout covering its
configured cadence, even when `idle_timeout` is zero or shorter than that
cadence. Warm VMs retain the configured idle-timeout behavior. Expired local
warm entries do not directly free shared capacity: remote inventory must
confirm disappearance through the existing grace period first.
Active renewal completes before release sets the warm timeout, so a concurrent
maintenance pass cannot extend an idle VM's lifetime. Warm-entry cleanup also
preserves ownership acquired by a new request during the sweep.
Ownership heartbeats remain independent of slow E2B timeout requests, preventing
control-plane delays from making active sandbox leases expire.

E2B snapshots `skills.container_path` when the provider starts and includes the
canonical root in its thread identity, warm-pool seed, and remote metadata. A
VM created for a different root is never adopted; reconciliation reaps it after
the configured grace period once no live peer owns it. Restart the Gateway after
changing the root.

E2B acquisition uses a bounded executor. Waiting acquisitions do not use the
default asyncio executor.

When an E2B sandbox expires between conversation turns, its replacement restores
the same user's saved thread files from `workspace`, `uploads`, `outputs`, and
the ACP workspace before tools can use it. Live sandbox reuse does not overwrite
remote files with older saved copies. Restoration failure or an exceeded upload
limit rejects the new sandbox. Transient failures may succeed on a later attempt.
Capacity breaches report the resource tree and exceeded cap: 100 MiB per file,
2,000 files / 512 MiB per tree, and 2,000 files / 512 MiB across the creation pass.
An operator must archive or remove unneeded files from the Gateway's persisted
thread directories to fit those limits before retrying; retrying unchanged data
cannot resolve a capacity breach. Deleting only the remote copies is insufficient.
Other restoration errors identify the resource tree and cause category; Gateway
logs retain the underlying exception for diagnosis.
Recovery requires the Gateway's persisted thread directories to remain available;
files that never synchronized before the VM disappeared cannot be recovered.
The existing release sync saves workspace/output files but does not mirror file
deletions, so saved copies of remotely deleted files can reappear on recreation.

Each E2B mount upload pass accepts at most 512 MiB and 2,000 files. The pass
also has a cooperative 120-second deadline. Thread restoration runs first and
shares these limits with skill projections and configured mounts. The provider
checks the deadline before each mount and during directory preflight. The deadline
stops new file uploads after it expires. It does not interrupt active filesystem
or E2B SDK calls.

An E2B VM keeps its slot until E2B confirms destruction. This rule covers
create and reclaim operations. Discovery can find a VM from another Gateway.
Shutdown closes an unowned discovery client without destroying its VM.
Release stops counting a transition when the VM enters the warm pool.
Shutdown races retry remote cleanup after a transient kill failure.
Reset destroys tracked active and warm E2B VMs. The old provider instance
cannot accept new acquisitions.

DeerFlow doesn't just *talk* about doing things. It has its own computer.

Each task gets its own execution environment with a full filesystem view — skills, workspace, uploads, outputs. The agent reads, writes, and edits files. It can view images and, when configured safely, execute shell commands.

The read-before-write gate ties each read mark to that `read_file` call's result, including custom tools returning multi-message `Command` updates. An unrelated result cannot authorize a write after a failed read or hide a successful read.

The default gate blocks writes, including appends, if it cannot verify the current file as UTF-8 text. It allows a new file only when the sandbox confirms that the path is missing. A failed read cannot supply text for `str_replace`. Files that literally begin with `Error:` remain editable on the built-in providers after a successful read.

Deeply nested JSON returned by tools, including `read_file`, keeps its original content when result analysis reaches the JSON parser's depth limit. Explicit tool failures remain errors with an unknown category when depth prevents analysis.
Tool-call arguments and clarification options nested past the JSON parser's recursion limit are treated as unusable opaque values instead of aborting the run.

On Linux and macOS, local sandbox `write_file` replacements and `str_replace` stage complete text before replacing the destination, so write, flush or publication errors retain the previous file. Existing write access is checked; ownership, permission bits, ACLs and extended attributes are transferred before writing staging content. Failure to transfer metadata aborts the save. Successful revisions get a fresh modification time, including empty saves; source-descriptor cleanup errors are warnings and do not change the save result. Files with set-id bits, macOS file flags or content-bound Linux privilege attributes are refused unchanged. Replacement requires parent-directory write access and publishes a new inode; other hard links retain the previous version. Symlinks follow the existing path-validation rules. Append writes, other host platforms (including Windows), shell writes and remote providers keep their existing behavior. This is not a concurrent-writer or power-loss recovery guarantee.

Loop warnings let agents save collected results before their final answer. If the save is blocked by the read-before-write gate, the agent may read the target file and retry the save once. A looping or stopped tool must be replaced by an available alternative; if no permitted save path exists or the retry fails, the final answer includes the collected results and reports that the file was not saved. When `present_files` is available, the warning also asks the agent to present the files it already created in `/mnt/user-data/outputs` before answering, so finished outputs are delivered. Recovery calls still count toward the loop limits, and a hard stop prevents further tool execution.

Ranged `read_file` calls count lines the same way on every sandbox provider: a line ends only at a newline. On E2B, BoxLite, Tenki, and OpenSandbox, a file with bare carriage returns (such as a saved progress log), form feeds, or Unicode line separators therefore returns the same lines as on the local sandbox, and the `start_line` a truncated read suggests points at the next unread line.

Concurrent reads and writes to the same file share a gate across synchronous and asynchronous tool calls. Async callers waiting for that gate do not occupy worker threads needed to finish the current read or write. Cancelling a waiting call leaves the current operation running; a call that already started file inspection still waits for that work to finish before releasing its gate.

The built-in `grep` tool searches either one text file or all matching text files below a directory, so an agent can search an uploaded document directly without first broadening the request to the entire uploads directory.
On the local sandbox, `grep(literal=True)` also searches long lines in minified text or single-line JSON, within the existing file-size limit. Case-insensitive literal matching avoids repeated-prefix rescans while preserving Unicode case behavior. Regex searches retain their long-line safety guard.

Across sandbox providers, returned previews show only the beginning of each matched line (200 characters by default), so a match later in a long line may not appear in the preview. Use the reported path and line number to inspect the source. The `truncated` flag concerns match-count limits, not preview length.
E2B's `glob` filter preserves spaces, quotes, and dollar signs in filename patterns, while wildcard matching and root-relative directory scoping remain unchanged.
E2B `grep` also preserves colons in file and directory names when reporting matching paths and line numbers.
`glob` and `grep` preserve non-LF separator characters, such as vertical tabs and Unicode line separators, inside returned paths on E2B, BoxLite, Tenki, and OpenSandbox; `grep` also preserves them inside matched text.

Remote `ls` excludes ignored descendants before applying its 500-entry listing limit, so dependency and build trees do not crowd out visible files. Explicitly listing an ignored directory still lists its contents; normal depth and output limits remain in effect.

AIO directory listings discard missing shell sessions so the next request can recover.
After a dropped connection, directory listings and persistent shell commands report an
unknown outcome without replaying the operation; later calls use a fresh session.

Current-upload context tolerates malformed attachment metadata: invalid filename
references and files that cannot be checked are skipped individually, while valid
attachments in the same message remain available. Unusable or display-overflowing
file sizes use the existing zero-size display fallback without dropping the file.
Probe errors are logged at debug level. Sizes of 1 TB or more that can be rendered
safely display as `>= 1 TB` to keep the prompt compact; stored byte counts remain
unchanged.

When `uploads.auto_convert_documents: true` is enabled, document parsing runs
outside the Gateway event loop for every file size, including small compressed
Office files. Cancelling an upload waits for its conversion worker before
removing the worker's temporary source. Automatic conversion remains off by default.

Uploaded Markdown outlines recognize ATX heading syntax, clean closing markers with a linear suffix scan, and skip HTML comment blocks and fenced and indented code examples, so hashtags and code comments do not
crowd out real document sections from the agent's heading preview. Indented bold examples are also excluded; PDF-style bold headings with up to three leading spaces remain supported.
Whole-title bold wrappers and adjacent PDF bold spans are cleaned; separate bold
spans joined by ordinary text retain their markers instead of losing only the outer pair.
Split-bold numeric table rows, including parenthesized years, signed values, and
currency-prefixed amounts, are excluded when any block after the section number
is a numeric column, so they do not consume the outline's heading budget.
UTF-8 Markdown files with or without a byte-order mark (BOM) produce the same
outlines and fallback previews, with original line numbers preserved.
Outline titles are limited to 200 characters and fallback previews to 2,000
characters per file, with truncation markers. Full uploaded files remain available
for targeted reads.

Converted upload outlines and previews require matching source and Markdown versions,
including modification timestamps. A detected change to either file invalidates its
previous conversion association, including equal-length edits. Older ownership records
without source timestamps or the Markdown modification timestamp are also rejected;
re-upload the source with `uploads.auto_convert_documents: true` to restore
conversion-backed outlines. Debug logs distinguish these legacy records, which need
re-registration, from a changed file. Files remain available, and unvalidated Markdown
conversions appear as standalone files in the agent's historical listing.
On Windows, `st_ctime_ns` may represent creation time; a same-size rewrite of either
file that restores the original `mtime` can evade validation. Timestamp checks are
conservative metadata validation, not a guarantee of content equality or tamper resistance.

Sandbox image downloads enforce the 20 MiB vision limit while reading, including model-context rereads. Oversized streams stop at the first over-limit chunk. Custom sandbox providers must accept and enforce the `download_file(..., max_bytes=...)` keyword; older implementations fail the image read instead of falling back to an unrestricted download.

Image bytes loaded for a vision-model call are transient: DeerFlow removes the hidden base64 message after the model consumes it so later checkpoints do not keep duplicating that payload.

After each run, DeerFlow records a workspace change summary for the run-owned `workspace` and `outputs` directories. The Web UI shows a compact "files changed" badge on the assistant turn; opening it reveals created, modified, and deleted files with text diffs when safe to display. Uploads are excluded because they are user inputs, not agent-generated changes, and stdio MCP temporary/debug files under the DeerFlow-owned `.mcp/` namespace are excluded because they are process-internal state (like `.git/` and `node_modules/`, any directory named `.mcp` is excluded at any depth). Large, binary, or sensitive-looking files are shown as metadata only.

Text capture for a workspace snapshot has a shared 1 MiB budget. Files beyond
that budget retain change metadata and hashes but show an omitted, truncated
diff. This limit also bounds the text cache; it does not make an otherwise
complete output listing incomplete or prevent delivery of those files.

The first agent invocation reuses the run's verified output baseline to avoid
a duplicate filesystem scan. Later invocations and final delivery checks scan
again. Files created in the run's outputs directory during agent setup can also
be handed over when the model omits them.

Opened returned files use a full-window view on narrow screens and a dock on wide screens. On a narrow screen, the browser’s Back button closes a file or report opened from the conversation and returns focus to its card or row. Opening the dock from a returned file card keeps the conversation at the card, or at the end if you are reading the latest reply. Download and Save to My files are labeled in the footer. The More menu offers sharing and other available actions. Save and share results stay with the open file, and eligible publications can be undone there. From a saved report, Open My files closes the preview and opens the file list.

Below the latest reply, Copy takes all of its text, and More lists the actions available for that reply, including Ask again when it is available. A refused Ask again shows a localized notice and returns focus to More. On screens with hover, earlier replies offer Copy and Branch conversation where available.

Files presented through `present_files` remain part of the thread's artifact state, and the Web UI restores the artifact panel and selected document after a page refresh. Long artifact lists scroll within the panel on desktop and in the mobile drawer, keeping every file reachable. When a completed response successfully presents between 2 and 50 files, its final file card also offers one ZIP download. Archive membership includes tagged tool presentations and explicit runtime handover from the terminal delivery receipt rather than browser-supplied paths, and the ZIP contains the current file versions, which may have changed since the response. The currently selected formal artifact is refreshed once when the run finishes so edits become visible without a manual reload. Installed artifact plugins can supply compact display projections while source view, editing, copying and downloads retain complete canonical bytes. Existing UTF-8 text artifacts under `/mnt/user-data/outputs` can also be edited and explicitly saved from the panel on Unix and Windows while the thread is idle; saves use content revisions to prevent overwriting agent changes. Source previews also recognize extensionless `Dockerfile` and `Makefile` artifacts by their file names.

Saving also bounds the existing-file read to 2 MiB plus one detection byte, so a
file that grows or is replaced after the size check is rejected without loading
the entire oversized file into memory.

If a file disappears while being hashed, the scan omits that file and continues
recording the others. A concurrent scratch-file removal therefore does not
discard the whole snapshot or suppress detection of other produced outputs.
This remains a best-effort scan, not an atomic filesystem snapshot.

Files presented through `present_files` remain part of the thread's artifact state, and the Web UI restores the artifact panel and selected document after a page refresh. Long artifact lists scroll within the panel on desktop and in the mobile drawer, keeping every file reachable. When a completed response successfully presents between 2 and 50 files, its final file card also offers one ZIP download. Archive membership comes from the terminal delivery receipt rather than browser-supplied paths, and the ZIP contains the current file versions, which may have changed since the response. The currently selected formal artifact is refreshed once when the run finishes so edits become visible without a manual reload. Existing UTF-8 text artifacts under `/mnt/user-data/outputs` can also be edited and explicitly saved from the panel on Unix and Windows while the thread is idle; saves use content revisions to prevent overwriting agent changes. A delayed background read cannot replace a successfully saved revision in the editor; cancelled preview and full-file reads also abort their HTTP requests. Source previews also recognize extensionless `Dockerfile` and `Makefile` artifacts by their file names. Unknown file types, including names such as `constructor` and `__proto__`, retain the download fallback.

Unsaved artifact edits survive switching chats, workspace pages, or visiting the
home page and returning in the same browser tab. Drafts stay in memory for the
current account until saved or discarded; changing accounts or signing out clears them.
Public showcase visits and unavailable Gateway auth probes retain hidden drafts
until authentication is known. Recovering as another account or confirming logout
clears the retained content.
Refreshing or closing the tab warns while any chat has unsaved edits. Draft file
contents are not stored in browser storage and do not survive a reload.

Artifact content revisions refresh when an output file is atomically replaced,
even if its size and modification time are preserved. Refreshing the preview
then provides the new revision for saving; an older preview still requires a reload.
Regular files over the 2 MiB editing limit use file identity and change metadata
for range validators without hashing the whole file. Conditional byte ranges for
regular files require a matching ETag; date-form `If-Range` requests receive the full current file.
Saving also bounds the existing-file read to 2 MiB plus one detection byte, so a
file that grows or is replaced after the size check is rejected without loading
the entire oversized file into memory.

CSV and TSV artifacts open as tables in the artifact panel and in a separate window. The preview preserves text values (including leading zeros), supports an optional header row, and pages through up to 200 rows and 50 columns from the initial sample. Long or multiline cells can be opened and copied in full. Switch to source to inspect or edit the file; downloads and separate windows use the saved version.

HTML previews resolve relative links and resources from the saved report’s
directory. A report can set its own base URL. An empty or malformed base
falls back to the saved file. Base examples in comments or scripts have
no effect. With no base tag or an empty base URL, contents links jump to
sections in the preview. On a phone, Back normally closes the file after
those jumps. If the report blocks scripts, Back may retrace the jumps first.

HartMesh displays the report in a sandboxed frame. The surrounding page
does not fetch and embed protected resources for the report. Images,
stylesheets or scripts that require sign-in may be missing. See
[File previews](docs/guide/file-previews.md).

Markdown report previews in the artifact panel and separate window resolve local
images from the report's own directory and conversation. Both relative paths
such as `./charts/summary.png` and absolute `/mnt/...` paths are supported;
external image URLs keep their existing behavior.

If the sample cuts a CRLF line ending in half, the preview keeps the earlier complete rows and omits the incomplete final record, including when its last field is quoted.

Text artifacts are streamed with HTTP byte-range support. A resumed download
validates its ETag against the file version that supplies its response bytes.
The Web UI initially loads at most 1 MiB, shows the preview size for larger files, and waits for
an explicit **Load full file** action before fetching the remainder or mounting
the full code editor. Editing becomes available once the complete file has loaded;
unsaved-change detection uses the full content, including when reverting edits
or deleting the portion beyond the initial preview. If a reload fails or returns
only a preview, users can still exit editing while retaining their unsaved draft.
Active HTML, XHTML, and SVG artifacts remain forced downloads at the Gateway
boundary.

With the installed Office presentation enabled, a workbook, Word document or
slide deck produced in an ordinary chat opens in the file panel. Download
retrieves the original file. Workbook cells show their saved values or, for
uncached formulas, the expression for that cell. [Office preview scope](docs/guide/file-previews.md)

Artifact previews and downloads preserve literal percent sequences in file names:
`report%20final.md` and `report final.md` remain distinct files. Markdown links
continue to accept URL-encoded paths.

The `write_file` guidance reflects the active model's output token limit, including custom-agent and thinking-mode overrides. For longer documents, the agent is guided to write sections with `append=True`; models without a known limit receive no numeric budget hint.

With `AioSandboxProvider`, shell execution runs inside isolated containers. With `LocalSandboxProvider`, file tools still map to per-thread directories on the host, but host `bash` is disabled by default because it is not a secure isolation boundary. Re-enable host bash only for fully trusted local workflows. Host bash commands have a wall-clock timeout, and long-lived processes should be started in the background with output redirected to a workspace log. If local command startup fails after spawning a child, DeerFlow attempts to kill and reap that child before propagating the startup error. On Windows, Git Bash/MSYS argument-conversion exclusions are limited to safe non-root virtual path prefixes, so host-native CLI launchers retain their normal MSYS compatibility. When the local sandbox falls back to PowerShell, it captures output as UTF-8 so CJK text does not depend on the Gateway host locale.

Docker AIO sandboxes default to their existing open egress behavior for
compatibility. Operators can set `sandbox.network.mode` to `isolated` or
`allowlist`; allowlist mode supports operator-defined domains and an interactive
Human Input card for temporary or sandbox-lifetime HTTP(S) approval. Private,
loopback, link-local, multicast, and cloud metadata addresses remain
unapprovable. Denied hostnames are rejected before DNS resolution.
Runs in `scheduled`, `webhook`, or `autonomous` interaction mode auto-deny
without opening a card. These unattended runs proceed with minimal assumptions
only for low-risk, reversible work; high-risk or irreversible work without
sufficient authorization returns a structured `BLOCKED` result naming the
missing decision, even if the model attempts to ask for clarification.
The trusted sidecar uses a dedicated per-sandbox egress bridge rather than
Docker's shared default bridge, and rejects ambiguous HTTP field names before
forwarding. See
[Sandbox configuration](backend/docs/CONFIGURATION.md#sandbox-network-policy)
for runtime requirements and the complete policy model.

`AioSandboxProvider` normally detects thread-data mounts from its backend: local
containers use the mounted gateway directories, while remote/provisioner
sandboxes receive uploaded files through explicit synchronization. Deployments
where both sides are guaranteed to share the same thread user-data directories
can set `sandbox.thread_data_mounts: true` to skip that per-upload sandbox
acquire and sync. Leave the field unset for automatic detection; setting it
incorrectly can make uploaded files unavailable inside the sandbox.

Failed upload commits report the original error even if temporary-file cleanup
also fails, for example because of a Windows sharing violation.
Once the file is published, a temporary-file cleanup failure is logged without
failing the upload; hidden staging files are left for the startup sweep.
If that sweep cannot scan an uploads directory, it logs a warning and preserves
its files while continuing cleanup elsewhere. A directory that disappears
during cleanup is skipped quietly.

Uploads, new skill support files, and new local sandbox paths reject Windows
reserved device names on every platform, including `COM¹`, `LPT²`, the console
aliases `CONIN$` and `CONOUT$`, and names with extensions such as `com³.txt`.
ASCII spaces before the extension do not make a device name portable:
`NUL .txt` and `COM1  .log` are rejected too. Ordinary names such as
`report .txt` are preserved unchanged.
Rename these files before creating or uploading them so the same file tree
remains usable on Windows.

Uploaded filenames matching `.upload-*.part` are rejected because that pattern is
reserved for temporary staging files. Rename such a file before uploading it.
The restriction includes Windows aliases with trailing dots or spaces and
case variants, such as `.upload-notes.part.`, `.upload-notes.part `, and
`.UPLOAD-NOTES.PART`, on every host.
The HTTP check recognizes both `/` and `\` as path separators, including on
Linux, when extracting the basename. The endpoint returns `400` with a rename
hint before publishing any file in a batch containing a reserved name, so the
chat reports the upload error instead
of continuing without the attachment. The SDK validates filenames for the whole
batch before copying any files. New project document names follow the same
restriction, whether defaulted from the source or explicitly supplied on upload
or promotion to the shelf; an older shelf document with a reserved name
remains downloadable but cannot be attached directly. Download it, rename it,
and upload it to the thread. This change does not recover or migrate older
thread uploads that already match the staging pattern.

Upload listings remain available during concurrent cleanup: removed files are
omitted, and if the upload directory disappears or is replaced by a file, the
listing returns any entries already collected. Permission and other operational
errors still surface.

This is the difference between a chatbot with tool access and an agent with an actual execution environment.

```
# Paths inside the sandbox container
/mnt/user-data/
├── uploads/          ← your files
├── workspace/        ← agents' working directory
└── outputs/          ← final deliverables
```

### Agentic Browser Control

Browser screenshots and Browserless captures publish complete content atomically.
New files use the host's normal creation permissions (typically `0644`), and
replacements preserve existing permissions, so sandbox code can read captures
when those permissions allow it.
If saving fails, the original error is preserved even when temporary-file
cleanup also fails; the previous output remains intact.
Cleanup failures are logged with the temporary-file path for troubleshooting.
Logging-handler errors cannot replace the save error or skip remaining cleanup.

Browserless reserves capture names with empty placeholders to prevent concurrent
captures from overwriting one another. Failed publication releases the placeholder;
if cleanup fails, Gateway logs a warning with its path and preserves the original
publication error or interruption.

`browser_screenshot` never replaces an existing `outputs/` file: a taken name
moves to the next free one, such as `report-1.png`.

Browser dependency auto-detection accepts `name`, `group`, and `use` in any
order within a tool entry, with either indented or indentless YAML lists.

Reading a page is not the same as *using* one. Alongside the read-only `web_fetch` and `web_capture` tools, DeerFlow ships an optional agentic browser tool group that keeps a live, per-conversation browser session so the agent can actually operate a page — navigate, read the interactive elements, click, type, submit forms, and follow multi-step flows on JavaScript-heavy sites.

Each action returns a fresh snapshot of the page's interactive elements, each addressed by a stable `[ref]` number, so the agent acts on what it just observed instead of guessing selectors. Outbound URLs are SSRF-screened by default, and the browser's TCP connections go through a local proxy that pins each one to the screened addresses, so a DNS answer that changes after the check cannot redirect them to a private host (WebRTC UDP is not covered). It is powered by Playwright and shipped as an optional extra so the core install stays lean:

```bash
cd backend
uv sync --extra browser
uv run playwright install chromium
```

Then uncomment the `group: browser` tool entries in `config.yaml` (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_get_text`, `browser_back`, `browser_screenshot`, `browser_close`). `make dev` / Docker startup detects an enabled `browser_navigate` tool and preserves the `browser` extra on dependency syncs. The Gateway fails startup if browser control is configured but Playwright is missing, and `/api/features` hides the Browser UI unless the backend can actually serve it. Keep `headless: true` and `allow_private_addresses: false` for anything but local, trusted debugging. Attaching to an existing Chrome with `cdp_url` cannot enforce DeerFlow's subresource/redirect SSRF guard and therefore fails closed unless `allow_unguarded_cdp: true` explicitly acknowledges that risk; use it only with a trusted local browser. Browser sessions are process-local; keep the Gateway to a single worker process while this tool group is enabled because ordinary uvicorn worker dispatch does not provide thread affinity. That means `GATEWAY_WORKERS=1`, and on the launches that pass uvicorn no worker count at all (`backend/Dockerfile`, `scripts/serve.sh`) also `WEB_CONCURRENCY` unset or `1`, since uvicorn takes the process count from it.

Existing, non-mock Custom Agent chats expose the same Browser Live controls when browser control is available and the agent either leaves `tool_groups` unrestricted or includes the `browser` group. An explicit tool-group allowlist without `browser` keeps those controls hidden.

Closing a login popup returns browser control to a surviving tab in the same session, preserving cookies and site storage. If every tab closes, the next browser action opens a tab in that same session. Recovered tabs are brought to the front in DeerFlow-managed browsers; CDP-attached Chrome keeps the user's current tab focus.

The workspace Browser Live client negotiates binary JPEG WebSocket frames,
keeps only the newest pending frame per display refresh, and revokes replaced
object URLs. Gateway control messages remain JSON, and clients that do not
request the binary capability retain the legacy JSON/base64 frame protocol.
Opening a Live connection has a 10-second handshake deadline. A stalled
handshake enters the existing capped backoff, with up to six reconnects;
successful connections reset that retry budget. The panel distinguishes connection
timeouts from other connection failures and shows recovery guidance, including
when retries are exhausted. Turn Live off and on to start a fresh retry budget.

### Context Engineering

When long chats exceed a model's input window, HartMesh can shorten older
tool output and remove earlier exchanges from the outgoing request. The current
question, its tool results and the saved conversation stay intact. See
[handling token limits](backend/docs/summarization.md#token-limit-errors).

**Table Tool-Output Synopses**: CSV/TSV row counts reflect logical records, so newlines inside quoted fields do not add rows. If parsing fails or exceeds the field limit, the synopsis reports an undetermined count. Outputs beyond the input-size limit still skip structured parsing.

**Isolated Sub-Agent Context**: Each sub-agent runs in its own isolated context. This means that the sub-agent will not be able to see the context of the main agent or other sub-agents. This is important to ensure that the sub-agent is able to focus on the task at hand and not be distracted by the context of the main agent or other sub-agents.

**Summarization**: Within a session, DeerFlow manages context aggressively — summarizing completed sub-tasks, offloading intermediate results to the filesystem, compressing what's no longer immediately relevant. This lets it stay sharp across long, multi-step tasks without blowing the context window.

**Tool Output Preview Budget**: Structured synopses of externalized results have a character budget. Long JSON keys and paths are shortened with `...`, and oversized synopsis bodies include a truncation notice. Raw head/tail samples, the full file reference, and `read_file` guidance are preserved; read the saved file for exact keys or complete output.

**Strict Tool-Call Recovery**: When a provider or middleware interrupts a tool-call loop, DeerFlow now strips provider-level raw tool-call metadata on forced-stop assistant messages and injects placeholder tool results for dangling calls before the next model invocation. This keeps OpenAI-compatible reasoning models that strictly validate `tool_call_id` sequences from failing with malformed history errors.

**Provider Safety Stops**: With `safety_finish_reason.enabled`, native OpenAI Responses `status=incomplete` with `incomplete_details.reason=content_filter` suppresses tool calls, including malformed calls, and removes their native frames from subsequent requests. Empty filtered responses receive an explanation; visible partial answers without tool calls are preserved.

**Visible Tool-Run Completion**: For interactive turns, DeerFlow retries an empty post-tool final response once, then surfaces a visible error instead of reporting a silent successful run.

**Run History**: Image-only user input is recorded once per run, even when the agent makes multiple model calls. Its media content remains in history without requiring a text summary.
Web history keeps separate tool results in their original positions when a
provider reuses a tool-call ID across turns or runs. Copies of the same result
are matched by their message ID. Legacy results without message IDs are kept
separately because their provider ID alone cannot identify an invocation.
A result delivered before its assistant still resolves when that call is unique
in the turn. Rebuilt results from the same current invocation keep one history entry.

### Reading a Referenced Conversation

Gateway API callers can opt into `read_conversation` and submit a
`conversation_references` list with a run. The lead agent can then read bounded
pages of the current visible text of those owned conversations. Read permission
expires with the run, and text in old messages does not grant access. Text the
agent has already read stays in the destination conversation after access
expires or the source is deleted. A message too long for one read carries a
continuation, so the agent can read the rest; it asks for the missing part only
if that read is unavailable.
SDK clients that cannot add top-level request fields may send the same list as
`context.conversation_references`, and `GET /api/features` reports whether the
tool is enabled. When it is, the web composer shows a "Reference a conversation"
button next to the attachment button: pick up to three of your recent
conversations, and they are attached to the next message only, shown as chips
in the composer and in the transcript. A conversation with a synth can be
neither read this way nor read others. There is no automatic history search. See
[configuration](backend/docs/CONFIGURATION.md#reading-referenced-conversations)
and the [request contract](backend/docs/API.md#referencing-a-previous-conversation).

### Share a conversation with your company

Open the conversation's menu and select **Share conversation with everyone…**. Review the messages and returned files before sharing. The conversation and its row in Chats show when a copy is shared. **Open the copy** opens the published version. If the conversation has changed, its header shows the day of the copy. **Share the conversation as it is now…** replaces the earlier copy, and **Stop sharing this conversation** removes it. Deleting the chat leaves its published copy in Company shared. To share access to a conversation with a synth, add a colleague to it instead.

Anyone with access to Company shared can read the published messages and download those files. Open and Download use the exact publication shown in the shared conversation. If someone removes or replaces the transcript or a file, its link reports that it is no longer available. Later messages and edits stay in the original conversation. You can remove the published copy from Company shared. If another operation is changing Shared, publishing and removal retry from the first storage check and share one wait budget of up to a minute.

If the published conversation cannot be read, its page lists the current contents of its folder in Company shared. Open **View current folder files** to browse the folder. For a recipient outside the company, use **Export** in the conversation header to download the transcript.

### Continue a shared conversation

Shared conversations shows who shared each copy and when. Select a file count to jump to the files, open a file to read or download it, and go Back to return to the same row. The person who shared the copy can open the original from **More**. Administrators and publishers with removal permission can remove the copy there.

Returning to the conversation list keeps the pages you loaded and focuses the conversation you opened. Files with the same name show their folders. Removing a shared file leaves personal files alone.

When you attach several files to a message, scroll through the attachments above the field. The end of each long filename stays visible so you can tell versions apart.

Open a published conversation in Company shared. **Continue** names who will answer. You can continue an earlier publication with its original synth when you still have access and it is available. Otherwise, your ordinary assistant can answer. The new conversation includes the published messages and copies of files that are still shared. In a synth conversation the copies go into its working folder, which only its participants can open. Removing the publication later leaves your chat and saved copies available.

Automatic memory extraction skips copied turns and continues to process your subsequent conversation. A deployment configured with model-operated memory tools uses those tools under its existing policy.

### Current Task Notes

Enable [task notes and history recall](docs/task-continuity.md) with `task_continuity.enabled: true`.
A task can retain up to eight notes. Parallel additions beyond the remaining slots return
`note_capacity`, preserving existing notes. When artifact-handle resolution is enabled,
capacity counts resolved keys; aliases for the same note share one slot.
Malformed non-dict sibling arguments do not consume slots or disrupt valid note calls.
Notes with invalid keys, content over 750 characters, more than four sources, or malformed
source IDs also reserve no slot. Existing keys can still be replaced or deleted. Slots freed
by sibling deletions or runtime failures (such as unavailable sources or policy denial)
become available in the next batch, when rejected additions can be retried.

### Long-Term Memory

The [Compose profile](deploy/compose/README.md#local-memory-search) can
match saved facts by meaning across languages as well as by words. Its
local EmbeddingGemma service needs a 7 GiB server and separately installed
model files under the Gemma terms. On 6 GiB servers, or while the model is
offline, searches use words. Set `HARTMESH_MEMORY_BY_MEANING=off` to keep
word search alone. Configuring an external embedding endpoint sends it
the text of every indexed fact, every search question and the messages
compared with saved facts during memory updates.

For database memory, set `memory.backend_config.embedding` in
[`config.yaml`](config.example.yaml) to use an embedding service.
Omit this block to keep searches local to the database. Existing facts
are indexed in the background. Try a short question for a match by
meaning, or enter a name or number exactly as it appears. While facts
are being indexed or if the service takes more than a second to answer
a search, HartMesh uses word matches. On startup the Gateway sends a
sample question to the configured service and waits up to three seconds.
After one slow search, the next question checks whether the service
has recovered. Other searches can use the time left in their own second
if that check succeeds. A failed check pauses attempts for 30 seconds.
The Gateway shares three active searches and seven waiting places across
conversations and explicit searches by default. See
[capacity and diagnostics](deploy/compose/README.md#sizing-memory-search) and the
[Gemma terms](deploy/compose/embeddings/TERMS.txt) before installing
the optional model files.

With the usual SQLite or PostgreSQL setup, DeerMem keeps your facts in the
application database. **Before upgrading**, stop every Gateway and back up
the home volume, the application database and any separate memory folder.
Start only the new version. It moves facts and learning progress before serving
requests and removes the old files after committing. Summaries are discarded.
An unreadable memory starts empty and its files stay in place. To roll back,
restore both backups together. See [the upgrade steps](docs/guide/memory.md#upgrading-to-database-storage).

Settings > Appearance > Language also supplies the preferred language for replies
and newly learned DeerMem facts on subsequent chat turns and
replays. Explicit user language requests take precedence. Existing memories are
not bulk translated, and other memory backends retain their own language policy.
Model-native reasoning text may still use another language.
Scheduled runs and MCP task notification runs do not inherit this preference;
their replies and memory updates continue to infer language from run messages.

Mem0 search and run context apply `failure_policy.read` to invalid record
scores, categories, and metadata. `fail_open` returns an empty result;
`fail_closed` reports a read error. A malformed later record never returns a
partial memory list.

With mem0 and Honcho, `failure_policy.read` covers only the recall a run does:
its injected context and its searches. Opening, exporting or downloading your
memory reports a failed read with either value: the memory routes answer 503,
Settings > Memory shows its load error, and a data download leaves the file out
and says so. The `memory_get` and `memory_add` tools report the failure to the
model, and the run continues. An empty memory is one the service returned empty.

**Settings > Memory** lists facts from your main chat and custom agents together.
Open a fact to see where it came from, correct it or delete it. **Add a fact**
writes to the main chat. **Forget everything** also clears your custom agents'
memories and your personal facts with synths. Deleting facts leaves earlier
messages and replies in place. Exporting one memory and downloading all your
account data have [different scopes](docs/guide/memory.md#managing-your-facts).

When you correct a fact, DeerMem keeps up to five previous versions, including
their sources, who made each change and when. Learning can use these to avoid
restoring an outdated fact. Searches and prompts for answers omit old versions.
If the new wording matches another fact, that fact gets the history.

Deleting a fact erases its current and previous texts and origins from memory.
The system records the request and deletion times to prevent older messages
from teaching it again. The chat keeps its messages. Earlier checkpoints can
still hold the memory the model received for those turns.

A download includes a separate file for each nonempty personal memory with
a synth, identified only by ID after access ends. In the usual middleware
mode a synth can use `memory_search` to look there only in a conversation
that has always been yours alone. A group, a branch carrying another person's
history and an assignment cannot use it. Automatic learning does not yet
populate this separate memory. A reply can mention private facts, so review
past replies before sharing a chat. The chat hides the synth's thinking.

DeerMem debounces pending updates independently per conversation, user, and agent.
`memory.backend_config.debounce_seconds` sets the quiet period (default 30 seconds),
and `max_wait_seconds` caps debounce deferral from the first pending update
(default 300 seconds). Activity in another conversation cannot extend that wait.
Extraction remains serial, so backlog and LLM latency can still delay completion.
Emergency snapshots of messages removed by compaction remain separate in arrival
order, so later compactions cannot replace earlier pending snapshots.
A backlog warning identifies the conversation, user, and agent at 32 pending emergency
snapshots and each doubling. These snapshots remain admitted beyond `queue_max_depth`
and stay in memory until processing. Check extraction latency when warnings appear;
process exit can still lose pending work.

Optional memory pre-screening and signal classification support TypeSafe (Jev)
and OpenAI Decisions. With `combine: auto`, their different endpoint paths keep
requests separate even behind the same gateway URL, model, and credentials.
Compatible requests to the same endpoint can still share one call. See the
[decision provider guide](backend/docs/GUARDRAILS.md).

The opt-in [DeerMem scope-isolation benchmark](backend/scripts/benchmark/deermem_scope_isolation/README.md)
checks semantic safety across facts and summaries, and fact routing across users
and agents. Failed extraction attempts are retryable execution errors, not safety passes.

For file-backed DeerMem, `memory.backend_config.storage_class: markdown` opts into tolerant
summary reads while keeping JSON writes and the existing UI. A hand-edited
`memory.json` can contain its JSON object inside a fenced `memory-json` block;
embedded backticks and later fenced notes are supported. Invalid UTF-8 bytes and
unparseable summary text are moved to `memory.json.corrupt-<timestamp>` for recovery
before rebuilding. File-access and I/O read errors preserve the original file and
fail the storage operation; retry after access recovers.
`storage_path` must point to the data root directory, not an existing JSON file.
Hand-edited DeerMem summaries and fact Markdown files may have a leading UTF-8
BOM; reads accept it, while writes remain BOM-free UTF-8.

Gateway shutdown drains memory updates before closing the backend, even when
shutdown is cancelled. Before that it ends the active runs and waits up to five
seconds for them, so that what a finishing run learned is saved too. What a run
that takes longer adds may be lost. Config reload failures are logged without
aborting runtime teardown. For Kubernetes, budget `terminationGracePeriodSeconds` for all shutdown
hooks, config/backend resolution, `memory.shutdown_flush_timeout_seconds`, and
backend close plus a safety margin. The flush timeout does not bound `close()`:
custom backends must make close quick or internally bounded, or shutdown can wait
until the process is forcibly terminated.

Most agents forget everything the moment a conversation ends. DeerFlow remembers.

DeerMem can optionally suppress near-duplicate extracted facts with
`memory.backend_config.fact_dedup_enabled: true` and
`fact_dedup_similarity_threshold` (default `0.7`, range `0.5`–`1.0`).
This local, deterministic word/CJK-bigram heuristic compares facts only within
the same user, agent, and category; it is not semantic equivalence detection.
It keeps the existing ID, text, and creation time, raises confidence to the
maximum, and refreshes the source only when confidence increases. Explicit
correction replacements and facts proposed for removal are protected from
near-duplicate merging. A merge does not count as user confirmation. The gate
is off by default and does not affect targeted fact updates.

DeerFlow also includes an optional `openviking` memory backend. It uses the
official `langchain-openviking` package to capture completed turns into stable
OpenViking Sessions and recall memory for prompt injection while leaving
DeerMem as the default. The initial integration supports one DeerFlow user with
one credential-bound OpenViking USER API key in `memory.mode: middleware` and
does not inherit arbitrary HTTP headers from `ovcli.conf`.
See [OpenViking memory backend](docs/OPENVIKING.md) for its configuration,
behavior, and current boundaries.

Across sessions, DeerFlow builds a persistent memory of your profile, preferences, and accumulated knowledge. The more you use it, the better it knows you — your writing style, your technical stack, your recurring workflows. Memory is stored locally and stays under your control.

DeerMem and mem0 capture user inputs and final assistant replies. Assistant
turns that request tools, including malformed or provider-raw calls, are
excluded from memory extraction even when they contain visible text.

DeerMem remains the default local backend. An opt-in `mem0` backend is also
available for the hosted mem0 Platform API or API-compatible self-hosted
servers. Its token-bearing `base_url` must use HTTPS by default; plaintext HTTP
requires an explicit local-development opt-in. See the
[mem0 backend guide](backend/packages/harness/deerflow/agents/memory/backends/mem0/README.md).

Malformed, undecodable, or excessively nested mem0 JSON responses, non-object
envelopes, and invalid result containers are failed reads. For search and run
context they follow the configured read failure policy: `fail_open` returns empty
recall data, while `fail_closed` raises a memory read error. A read of the whole
memory always reports the failure. An invalid later page does not return a
partial list.
Listing format errors identify the failing page.

An opt-in `honcho` backend is available for self-hosted or hosted Honcho (v3
API). It builds user-model memory — long-term preferences and a cross-session
working representation — on Honcho's server side, so the backend makes no LLM
calls locally. Each user gets an isolated workspace derived from `user_id`; a
missing user id fails closed instead of falling back to a shared workspace.
Framework-hidden user messages are excluded from Honcho writes; the host's
human-input filter preserves valid user clarification answers carried in hidden messages.
If that filter raises an exception, only the affected hidden message is skipped;
other messages in the batch can still be captured.
Fact CRUD and Settings-page fact editing are not available for this backend. See
the [Honcho backend guide](backend/packages/harness/deerflow/agents/memory/backends/honcho/README.md).

Memory updates now skip duplicate fact entries at apply time, so repeated preferences and context do not accumulate endlessly across sessions.
Legacy memory files are normalized when read or imported, including recoverable fact metadata, so older local data remains usable as the schema evolves. Frontend and backend normalization use confidence `0.5` when missing or invalid, default blank sources to `unknown`, and trim fact content. A stored confidence that cannot become a finite float, such as an unbounded JSON integer in a hand-edited file, also falls back to `0.5` instead of failing a memory read, import, prompt build or relevance ranking.

In the default DeerMem `middleware` mode, automatic extraction now classifies every proposed fact by scope, durability, and authority before a deterministic write gate accepts it. Personal memory accepts descriptive facts, including temporary facts with an expiry in database storage. Personal memory excludes project facts. A synth’s own database memory also accepts durable, descriptive project facts about its work. Installations using custom templates keep their previous rules until they [switch learning instructions](docs/guide/synth-memory-prompt.md). One-time action permissions stay in the conversation. File-backed summaries require both user scope and descriptive authority, contradiction removals are scope-gated, and a replacement-dependent removal is applied only when its replacement actually survives validation and storage. These classification labels are extraction-only metadata, add no extra LLM call, and are not written into the fact files. The explicit CRUD tools in `memory.mode: tool` remain a separate, model-directed path. Deployments that override the bundled DeerMem prompts via `memory.backend_config.prompts_dir` must add the new classification fields to their custom templates (the `memory_update` fact/summary/removal formats and the `consolidation` consolidated-fact schema): the write gate fails closed, so an un-migrated template stops every extraction-driven fact, summary, and removal write, surfacing only through the `rejected_by_scope_gate` metrics and the high-rejection-rate warning.

Each database memory holds **5,000 lasting facts** by default. When it fills,
the least recently used eligible fact goes first. Facts you enter or correct
by hand are protected. If all are protected, make space before adding another.
Lowering the limit removes excess facts gradually on saves that add facts.
An import over the limit is refused. `memory.backend_config.max_facts`
accepts 10 to 10,000. Remove an older explicit value to get the new default.
File storage defaults to 100 and caps the limit at 500. The eviction settings
below apply to files.

When a fact scope reaches `max_facts`, DeerMem still uses the historical confidence-only eviction order by default. Operators can opt in to `memory.backend_config.fact_eviction_policy: hybrid-v1`, which combines bounded confidence (65%), explicit-confirmation freshness (25%), and query-driven access heat (10%). Hybrid signal metadata is collected only while hybrid-v1 or shadow mode is enabled. Automatic confirmation from lexical reinforcement signals and model-selected fact IDs is disabled: a phrase elsewhere in a batch cannot establish that the user confirmed a particular fact. Existing confirmation metadata remains readable; extraction and injection never increment it. Custom prompts may retain factsToReinforce for compatibility, but that proposal alone cannot update confirmation counters or reset staleness. Access heat is stored in a separate decaying sidecar and increases only when `memory_search` actually returns the fact, so reads do not rewrite canonical Markdown or its `updatedAt`. Hybrid mode also reserves a bounded minimum of correction slots (10% of the cap, at most 10; unused slots return to normal competition). Capacity deletion remains physical, but a bounded metadata-only audit records fact IDs, categories, policy scores, and reasons without copying fact content. `fact_eviction_shadow_enabled: true` evaluates hybrid-v1 alongside the default policy without changing actual retention. This feature adds no LLM invocation and can be rolled back by selecting `confidence`.

When `lastConfirmedAt` is absent, hybrid confirmation freshness and staleness review use `createdAt`. Repeated mentions in conversation do not refresh either timestamp.

For installations still using **file storage**, the following details apply.
Personal memory in the database has no shared summary or Markdown index.

Each user with file storage has one `memory.json` containing only the project-independent `user` and `history` summaries; every fact is a canonical Markdown file below `agents/{agent_name}/facts/`. Existing lead-agent middleware, API, Settings, import/export, and embedded-client calls that omit `agent_name` resolve inside DeerMem to the reserved `__default__` bucket. That bucket is outside the valid custom-agent name grammar, so a real custom agent named `lead-agent` has a separate fact repository and deleting a custom agent cannot delete a memory-only directory without `config.yaml`. Public agent identifiers are case-insensitive and canonicalized to lowercase. Runtime/API readers still receive a compatibility `facts` array for the selected/default agent, so the frontend does not read agent facts from `memory.json`; structured Markdown `source` metadata is projected to the historical string field at the MemoryManager boundary. An unscoped Clear All first migrates facts from unread legacy per-agent JSON without adopting its soon-to-be-cleared summaries, then removes shared summaries and facts from every agent bucket while preserving agent configuration files, so a later read cannot resurrect skipped legacy facts; an explicitly agent-scoped clear removes only that agent's facts. On first normal read, old facts embedded in the user JSON are migrated automatically to `__default__`; facts written to the earlier implicit `lead-agent` bucket are also moved when that directory is not a real custom agent. Migration and normal writes notify the configured retrieval adapter only after durable storage locks are released. File storage uses a scope-aware SQLite FTS5/BM25 adapter by default, stores only rebuildable derived index data under `.retrieval/` (or under `memory.backend_config.retrieval_index_path` when set; a relative value resolves against `storage_path`), and rebuilds it in the background during Gateway startup or lazily on the first scoped search. A corrupt derived index is recreated automatically. When several Gateway instances share one `storage_path`, point `retrieval_index_path` at instance-local disk: SQLite's WAL mode is unsupported on network filesystems, each instance re-syncs a user's index on its next search after a peer writes, and a declared multi-instance deployment (`deployment.multi_instance: true` / `DEER_FLOW_MULTI_INSTANCE=1`) that leaves the index under the memory root logs a warning at startup. The Helm chart mounts a Pod-local `emptyDir` for it. Set `memory.backend_config.retrieval_adapter` to an empty string to disable it and use the local substring fallback. Chinese tokenization is optional; install the backend `memory-zh` extra (`uv sync --extra memory-zh`) for jieba-assisted sub-phrase search. Journaled writes, a shared user lock, and optimistic user-memory revisions prevent silent lost updates.

If a full-text query is malformed, DeerMem can retry it as individual terms.
If the index is unavailable, DeerMem searches saved facts within the same
user, agent and category. A broken index alone cannot establish that a
search has no matches.

FTS5 search selects the highest combined BM25, time-decay, and confidence scores across all matching facts before applying the requested result count. Requesting fewer results preserves the same ranking.

Set `memory.backend_config.retrieval_relevance_enabled: true` to opt into deterministic relevance/confidence ranking and query-aware injection. This **bypasses `retrieval_adapter` for search**, including the default FTS5/BM25 and custom adapters; indexing remains configured. `retrieval_relevance_weight` controls the blend and `retrieval_diversity_weight` enables near-duplicate penalties (default 0). Scoring uses at most the first 4096 characters and 128 tokens per query/fact. Search diversifies only up to `top_k`; injection diversifies guaranteed and regular facts independently until their token budgets are reached. Leave the feature disabled to retain the existing retrieval and injection behavior.

Lexical relevance measures IDF-weighted coverage of distinct query terms, so
repeated partial matches cannot tie a complete match merely by saturating the
score. Prefix matches require one complete token to prefix the other, not just
four shared characters. For uploads, query-aware injection uses the preserved
user request rather than the prepended file descriptions; attachment-only
messages retain query-less injection. Older custom memory backends can keep their existing `get_context`
signature: prompt injection and the inherited async wrapper pass `query` only
when that callable supports the keyword and the hint is not `None`.
Search and automatic injection use the same IDF weighting for the same
user/agent candidate scope. Category-filtered search and injection's separate
guaranteed/regular token budgets can still yield different final selections.

With database storage, a person's chat receives a selection of facts in both
`middleware` and `tool` mode. In `middleware` mode DeerMem learns after a turn.
In `tool` mode the model decides when to add, change or delete a fact. A synth
in tool mode looks facts up itself. File storage gives tool mode only the shared
summaries. Setting `memory.injection_enabled: false` removes the initial memory
block in both modes and the extra search tool in middleware mode.

In both modes `memory_search` uses the first 2,000 characters of the query.
Tool mode takes a result limit (default 10).

In `middleware` mode an agent can use `memory_search` to find facts that
were left out of the initial memory block or saved later. It searches only
the memories the run may read. A reply can search eight times. Each search
returns up to ten results within about 1,500 tokens. Tool policies apply.

In both modes, database-backed DeerMem can combine word matches with
matches by meaning. When both lists have results left, every fifth place
goes to a word match. A search by words alone needs a word in common,
even with `retrieval_relevance_enabled`. Try a different wording if
the first search misses a fact.

Middleware search requires memory and injection to be enabled and a backend
that can search multiple memories, such as `deermem` or `mem0`. Subagents
cannot use it. A read failure is reported to the model. With
`failure_policy.read: fail_closed`, it ends the run.

In both modes a result is the item's text, escaped, with its date and, where several memories are searched, whose it is. In `tool` mode it also has the id, because `memory_get`, `memory_update` and `memory_delete` take it. Backends other than `deermem` and `mem0` give their facts whole, as before.

In both modes, what the model asks and what `memory_search` and `memory_get` answer stay in the reply being written. The chat, its events and downloads show that the model looked, without the question or the result, and a later message starts without them, so the model looks again if it needs to. Live and replayed streams also hide questions and results saved by earlier versions. When replay starts midway through an older tool call, the chat omits any arguments it cannot safely match to a tool. The person whose chat it is still sees the model's thinking, which can mention what was found. Tracing, if an operator turns it on, still records the requests sent to the model, and those contain the question and the result.

An individual Custom Agent can opt out of memory without changing the global setting. Add `memory_enabled: false` to that agent's `users/{user_id}/agents/{name}/config.yaml`. The agent still receives the current-date reminder, but DeerFlow does not inject recalled memory, queue passive or summarization-driven memory updates (including manual `/compact`), expose memory tools, or add memory-tool instructions for that agent. If an existing agent is switched off, its previously injected memory block is removed from checkpoint state before the next model call while its date reminder and conversation remain. Omitting the field (or setting it to `true`) preserves the existing global `memory` behavior.

For file storage, single-fact repository operations are genuinely incremental: an upsert/delete reads, journals, writes, and re-indexes only the addressed fact files, and returns an explicit incomplete delta rather than a cache-dependent fake full document. Summary change sets merge the supplied `user`/`history` child keys over the persisted sections so a partial update cannot erase omitted siblings; full imports normalize both sections to the complete compatibility schema before applying replacement values. Imports reject malformed fact lists or blank/non-text content with HTTP 400 before changing stored memory; recoverable legacy metadata still receives defaults. An explicit empty fact list remains an intentional clear. Manager/API compatibility methods materialize a fresh full document only when their public response contract requires one. Fact-level point operations use separate expected user-memory and fact revisions and may explicitly rebase when every addressed fact precondition still holds. Snapshot-derived operations such as scoped clear, capped create, consolidation, and trimming never replay stale delete/trim sets: a manifest conflict reloads the complete document and recomputes the operation, with a bounded retry. Fact paths use the first two hexadecimal characters of `SHA-256(fact_id)` so generated `fact_*` IDs distribute across shards. The cache token combines the shared JSON's nanosecond mtime, size, and persisted revision; this prevents coarse-mtime same-size writes from returning stale data without scanning fact files. Direct out-of-band Markdown edits require an explicit reload. Storage-specific conflicts and corruption are translated at the MemoryManager boundary; the Gateway returns conflict as HTTP 409 and a stable, non-sensitive corruption error as HTTP 500. Full-document `save()` remains a compatibility API and computes a diff before writing; malformed or missing `facts` can no longer silently erase an agent's Markdown files. Legacy migration preserves non-empty `user`/`history` before deleting an agent `memory.json`; conflicting summaries keep the legacy file and fail loudly instead of choosing a winner.

DeerMem backup imports restore saved fact contents even after those facts have
been edited, using the current stored revisions to protect the restore. Older
backups may omit fact revisions. Backup revisions are validated before the
importer substitutes current revisions. Rejected imports preserve stored memory.
A concurrent write during import still returns HTTP 409 so the caller can reload
and retry.

For people using the database, `migrate_memory_markdown.py` and
`load_memory_sample.py --target` refuse to operate on files. The Gateway
handles the move. To try the sample on a disposable account, sign in as
that user and send the contents of `backend/docs/memory-settings-sample.json`
as the JSON body of an authenticated `POST /api/memory/import` request.
This replaces the main chat's facts. Leave out `agent_name`.

**File storage only.** Older JSON facts move to the `__default__` Markdown
bucket on first read. To inspect or run that file conversion from `backend/`:

```bash
PYTHONPATH=. python scripts/migrate_memory_markdown.py --all-users --dry-run
PYTHONPATH=. python scripts/migrate_memory_markdown.py --all-users
# A custom DeerMem root or original non-directory-safe identity can be explicit:
PYTHONPATH=. python scripts/migrate_memory_markdown.py --storage-path /path/to/deerflow-home --user-id 'test@example.com'
```

The v1-to-v2 storage migration is one-way for a running application: pre-PR code does not read Markdown facts. Before upgrading a persistent deployment, stop DeerFlow and take a filesystem snapshot or full backup of the configured memory storage root. The migration also durably retains each destructive JSON source beside the original path as `{manifest_filename}.v1.bak` before writing v2 data; an existing mismatched backup or a backup-write failure stops migration without modifying the v1 source. This local backup preserves pre-migration data but is not a substitute for a full snapshot and does not contain facts created after the upgrade.

`--user-id` may be repeated. `--all-users` discovers the existing directory-safe buckets below the selected storage root; standalone integrations that passed raw IDs containing characters such as `@` should use the original value with `--user-id`. A failed user's migration is reported without hiding the rest of the audit, and the command exits non-zero when any user fails. The automatic first-read path remains enabled, so running this CLI is not required for startup.

## Recommended Models

DeerFlow is model-agnostic — it works with any LLM that implements the OpenAI-compatible API. That said, it performs best with models that support:

- **Long context windows** (100k+ tokens) for deep research and multi-step tasks
- **Reasoning capabilities** for adaptive planning and complex decomposition
- **Multimodal inputs** for image understanding and video comprehension
- **Strong tool-use** for reliable function calling and structured outputs

MindIE XML tool-call arguments support signed, fractional, and exponent JSON
numbers. If a number overflows, underflows to zero, or exceeds Python's integer
digit limit, the complete argument stays a string, including nested JSON lists
and objects, so parsing does not silently change its value. Python-literal sets
and tuples containing non-finite floats also retain the complete argument as
text, including when nested in other containers. Dictionary keys and values
are checked recursively as well.

## Embedded Python Client

User messages are framed as untrusted input. Reserved XML-like tags are escaped
for model context only when present; tag-free URLs and shell commands retain
their ampersands unchanged. Encoded payloads include a note to decode exactly
once when reproducing the original text in files, code, or tool-call arguments. This preserves XML
angle brackets and literal HTML entities in verbatim-content requests while
keeping user-supplied tags separate from framework instructions. Copied encoding
notes are treated as user text; only request-local program state permits reuse
of an already encoded frame.

`chat()` and `stream()` preserve text appended by model middleware before the
first state snapshot, emitting only the suffix after the streamed text.

For `DeerFlowClient(agent_name="researcher")`, the named agent's `mcp_plugins`
selection applies to both the lead agent and its `task` / `batch_task`
delegations: `null` inherits all enabled MCP plugins, `[]` selects none, and
installation IDs select only those plugins. Call `client.reset_agent()` after
editing the saved agent configuration to refresh the selection.

`DeerFlowClient.stream()` includes `summary_text` in each `values` event. This is the current compacted context summary, or `None` when absent. Consumers can record changes without reading checkpoint internals; repeated snapshots may carry the same summary, and an initial snapshot may already contain one from an earlier turn.

DeerFlow can be used as an embedded Python library without running the full HTTP services. The `DeerFlowClient` provides direct in-process access to all agent and Gateway capabilities, returning the same response schemas as the HTTP Gateway API.

The HTTP Gateway exposes `DELETE /api/threads/{thread_id}` to remove a thread's
files, checkpoints, and metadata. If checkpoint deletion fails, the Gateway
returns 500 and retains the owner record for retry.
[Thread cleanup API](backend/docs/API.md#thread-cleanup)

An embedded `DeerFlowClient(config_path="custom/config.yaml")` keeps the process
config singleton on that file, even after a working-directory change. Later edits
to the file are still detected. Call `reload_app_config()` without a path to resume
ambient config discovery, or `reset_app_config()` to clear the cached selection.

For database-backed run events, deleting a run preserves its thread's sequence watermark. Thread deletion removes that watermark once no events remain, allowing a recreated thread to restart at sequence 1. Owner-scoped deletion preserves the watermark when another owner's events remain.

Single-process JSONL event storage also retains the thread sequence watermark
across run deletion and restarts, so clients using `after_seq` do not miss later
messages. Keep `runs/.seq-watermark` with the run files when backing up this
backend. New or replaced watermarks inherit the deleted run file's permission bits.
Deleting the complete thread removes the watermark and resets allocation.

Thread IDs may be supplied by callers and do not have to be UUIDs. Explicit
IDs must contain 1–64 ASCII letters, digits, hyphens, or underscores
(`^[A-Za-z0-9_-]{1,64}$`). DeerFlow generates a UUID only when `thread_id` is
omitted or `None`; an explicitly supplied empty string is invalid.
Concurrent `POST /api/threads` requests and automatic run metadata creation share
same-ID admission in one Gateway, preserving the first thread's metadata and status.
HTTP retries also preserve its current checkpoint. SQL-backed Gateways retain
duplicate-insert recovery across workers.
Existing route-addressable threads created under older, looser rules remain
readable and deletable, but cannot start new runs or create new filesystem or
sandbox state. Legacy deletion skips local path cleanup when the ID is not
safe under the canonical contract. For canonical legacy threads whose
conversation exists only in LangGraph checkpoints, DeerFlow seeds an empty
run-event feed from the checkpoint before the first new run so
`/messages/page` keeps both the old and new turns.

```python
from deerflow.client import DeerFlowClient

client = DeerFlowClient()

# Chat
response = client.chat("Analyze this paper for me", thread_id="my-thread")

# Streaming (LangGraph SSE protocol: values, messages-tuple, end)
for event in client.stream("hello"):
    if event.type == "messages-tuple" and event.data.get("type") == "ai":
        print(event.data["content"])
    elif event.type == "messages-tuple" and event.data.get("type") == "tool" and "artifact" in event.data:
        # Structured tool artifacts (for example, ask_clarification cards)
        # are preserved when the ToolMessage provides one.
        print(event.data["artifact"])

# Configuration & management — returns Gateway-aligned dicts
models = client.list_models()        # {"models": [...]}
skills = client.list_skills()        # {"skills": [...]}
client.update_skill("web-search", enabled=True)
client.upload_files("thread-1", ["./report.pdf"])  # {"success": True, "files": [...]}
client.set_goal("thread-1", "finish the implementation and make all tests pass")
client.get_goal("thread-1")       # {"goal": {...}} or {"goal": None}
client.clear_goal("thread-1")
```

When continuing a thread, `values` still contains the full conversation state, while `messages-tuple` and `end.usage` cover only the current turn.

The embedded client's `end.usage` sums usage deltas across streamed chunks,
including providers such as native Gemini that report usage more than once per
reply. The completed message's usage is reconciled without counting those
chunks again; a lower completed-message count does not subtract tokens already
reported by chunks. Signed provider corrections in chunks remain supported, as
do providers that report usage only at completion.

Concurrent `upload_files()` calls preserve filenames absent at the start of each
call by assigning numeric suffixes and returning the actual saved names. The same
rule applies to new Markdown companions. Exact names already present retain
replacement behavior. Convertible files use one private source capture through
all filename retries and conversion, preserving the original permissions and
timestamps. Detected staging-file substitution is rejected; staging cleanup
failures are logged without masking the upload outcome.

The HTTP Gateway accepts `values`, `messages-tuple`, `updates`, `debug`, `tasks`, `checkpoints`, and `custom` stream modes. Unsupported modes such as `messages` and `events`, unsupported non-default run options such as webhooks, delayed execution, or `multitask_strategy="enqueue"`, and undeclared SDK options such as checkpoint durability overrides return `422` before execution instead of being silently ignored or downgraded.

All dict-returning methods are validated against Gateway Pydantic response models in CI (`TestGatewayConformance`), ensuring the embedded client stays in sync with the HTTP API schemas. See `backend/packages/harness/deerflow/client.py` for full API documentation.

## Projects

Projects group related conversations under a shared name, instructions, and
document shelf. In HartMesh these capabilities are available through the
Gateway's `/api/projects` APIs. The product does not currently expose the
upstream Projects or Trash pages; see [product scope](docs/FRONTEND_ISOLATION.md#product-scope).

A conversation joins a project through the thread creation or membership APIs.
Runs never modify membership: submitting a message
cannot assign or reassign a conversation. Moving a conversation out of a project
keeps it unassigned until it is explicitly moved again.

Projects require the current database tables and columns. A database stamped
`0019_thread_incarnations` from the older 0018-based rollout is rejected at
startup if the project schema is missing. Follow the
[offline database recovery procedure](docs/database-forward-revision-recovery.md)
before starting this build against that database.

### Project instructions

Each project stores free-form instructions — background, conventions, and
constraints that apply to every conversation in the project — editable through
the project API. When a run starts on
a member thread, the Gateway pins the project's current state once and renders
the instructions as a bounded, request-scoped `<project>` block for that run
only: the block never enters the system prompt or persisted history, and every
new run sees the latest saved instructions. Instructions are capped at
`projects.instructions_max_bytes` UTF-8 bytes (default 8192, range 256–262144);
multi-byte characters count as their UTF-8 byte length. Oversized instructions
are rejected with a `422` at write time and are never silently truncated.

### Document shelf

Each project has a document shelf managed through
`/api/projects/{project_id}/documents`:

- **Upload** a file (one file per request). Shelf size
  limits reuse `uploads.max_file_size` (default 50 MiB); re-uploading identical
  content returns the existing entry instead of creating a duplicate.
  Oversized uploads return `413`; deduplicated uploads return `200`. Staging
  cleanup failures are logged without replacing these outcomes or a missing,
  foreign, or archived project's `404` response.
  Cancelling a shelf upload discards its partial file after any active disk
  operation finishes; waiting for further upload data remains cancellable.
- **List** entries with name, size, modified time, and provenance (uploaded vs.
  saved from a conversation), and preview or download any entry.
- **Save to project** from a member thread's uploads or outputs through the
  `from-thread` endpoint.
- **Attach to thread**: copy a shelf file into a thread's uploads through the
  normal ingestion pipeline, so the conversation can work with it directly.

New shelf names, including explicit upload `name` and promotion `shelf_name`,
follow ordinary upload filename validation. Names containing NUL, Windows
reserved device names (such as `CON.txt`), or trailing dots are rejected with
`400` before bytes are staged.

On native Windows, the document shelf uses extended-length filesystem paths
so deep workspace directories and long filenames can be uploaded, downloaded,
restored, and purged without enabling the system-wide long-path setting.
Filesystem limits on individual path components still apply.

Runs on member threads also receive a bounded `<documents>` index rendered per
run from the pinned snapshot (capped by `projects.shelf_index_max_entries` and
`projects.shelf_index_max_bytes`), and the agent can page the shelf and read
documents with the `list_project_documents` and `read_project_document` tools.

Document character counts use a bounded, thread-safe cache; concurrent reads
do not serialize full file scans behind its cache lock.

Shelf conversion cleanup failures are logged without replacing the read result
or its original error. Cancelled reads wait for their staging cleanup to finish;
files that cannot be removed remain eligible for the existing retention sweep.

### Archive read semantics

Archiving a project freezes writes but keeps reads. Threads in an archived
project still run and still receive the project's instructions and shelf index,
and the shelf remains fully readable: listing, preview/download, the
conversation-file listing, and attach-to-thread all keep working. Uploads,
save-to-project, and moving individual shelf files to trash require an active
project, and a trashed document cannot be restored into an archived one.
Deleting an archived project remains allowed and moves its whole shelf to
trash.

### Trash

Deleting a shelf document moves it to trash instead of erasing it: the entry
keeps its bytes and a snapshot of its origin project for
`projects.trash_retention_days` (default 30) before the retention sweep may
purge it permanently. The owner-scoped trash API lists trashed documents with
their origin project and remaining retention and supports restore, permanent
deletion, and emptying trash. Permanent deletion is immediate; the retention
window only bounds how long an entry may sit there
before the retention sweep reclaims it. Restore returns the document to its
origin project, or to a project you pick when the origin is gone or archived;
if the target already holds an identical active file, the entries merge.
Deleting a project moves its entire shelf to trash in the same step.

If the retention configuration cannot be read, automatic cleanup is deferred
and the trash listing remains available. Cleanup resumes with the current
configured retention window once the configuration is readable again.

Permanently deleting read-only documents also works on Windows. A file that is
already missing does not block deletion; other filesystem errors keep the entry
in Trash for retry. Permissions on symlink targets are preserved.


## Scheduled Tasks

The Scheduled tasks page shows your enabled and running tasks against the
per-person limit. The same limit applies when you add a task on the page or
through a chat, and when you resume or reschedule an inactive task. If you
reach the limit, pause or delete a task, or wait for one to finish.

In the web workspace, scheduled failures and automatic pauses appear above the
current page with a link to the task. Opening that task or dismissing the notice
clears it across browsers. The Scheduled tasks list still shows which recurring
tasks are failing, and run history links to conversations that started.
Scheduled-task actions explain why they could not complete and what to do next.
When an edit is refused, the form keeps the values you entered.

On Chats, choose **More** beside a conversation to rename or delete it. If the options cannot load, your results stay in place. Choose **More** to try again.

Chats marks conversations a scheduled task started and conversations where
a task keeps answering. Task-created conversations stay out of Recent chats
unless you pin them. You can still find them in Chats or the task history.

The Scheduled tasks list groups active, paused and finished tasks. Open a task
to see its next time (left out once it has passed), what it does and the conversations from its history.
The last result includes work you started with **Run now**. If the list or
history fails to load, choose **Try again**.
When a task runs, the conversation shows its name, the scheduled time and
the instructions you gave it. Use **Open the task** to see its history. In a
conversation used by multiple tasks, open the conversation menu to list them.

A task's times use its own time zone. Search for a city by its current or
former name. The first scheduled time accounts for clock changes.
Administrators can expand **Details**
when a refused task action has a server explanation.

Choose **New task**, name it and describe what it should do. Pick a repeating
schedule or a single date, then check the first run in the selected time zone.
**Custom** previews the next three times for a cron expression. Each run can
start a new conversation or answer in one you choose. Use **Make a copy** to
start from an existing task and adjust the draft before scheduling it.

Your own Telegram bot for ordinary chat can also send a notice when a
scheduled task first fails or is paused automatically. Repeated failures stay
quiet until you open the task, dismiss its web notice, or the task runs
successfully. Your Telegram notification preferences, quiet hours and daily
budget apply.

DeerFlow now includes a first-class scheduled-task MVP in the workspace.

Editing a one-time task's title or prompt preserves its original execution time, including seconds and the selected occurrence during a daylight-saving clock rollback. Changing its date, time, or timezone recalculates the execution time. Switching tasks while editing loads the selected task's own title, prompt, and schedule.

An unchanged one-time execution time can still be saved within `scheduler.min_once_delay_seconds` of its run. New execution times and reactivated finished tasks must satisfy that minimum delay.

Current MVP capabilities:

- Manage tasks at `/workspace/scheduled-tasks`
- One-time task forms reject local times skipped by daylight-saving transitions; select another time before creating or saving the task.
- Existing one-time tasks display the scheduler's execution time even when a conversation or API saved a local time skipped by daylight saving. Local times without an explicit offset use the first occurrence of a repeated hour.
- Choose whether each scheduled task reuses a thread and its conversation history or creates a fresh thread per run
- Pin each task to `lead_agent` (default) or a custom agent the owner already has; unknown names are rejected
- Sending `assistant_id: null` in a scheduled-task PATCH resets the task to `lead_agent`; omitting `assistant_id` preserves the current agent, including when that custom agent has since been deleted
- Duplicate an existing task into the create form as an editable draft without copying its run history
- Support `once`, `cron`, and `interval` schedules
- Editing or duplicating an interval task preserves its saved cadence until the interval is explicitly changed, including sub-minute intervals allowed by the operator's scheduler configuration
- Run background scheduled executions as non-interactive DeerFlow runs (`ask_clarification` is not exposed there)
- Persist a due execution as `queued` when its reused thread or the global execution budget is busy, then launch it when capacity is available; queued occurrences survive Gateway restarts and fail after `scheduler.queue_timeout_seconds`
- Retrying a busy scheduled task keeps its execution slot while an earlier recovery pass is still in progress.
- A scheduled run whose completion hook fails is finalized from its durable terminal run on the next scheduler poll instead of staying `running` until a restart.
- A recurring task whose saved schedule can no longer be computed (for example, its timezone is missing from the time zone database after an upgrade) is paused with the reason as its last error, and every other task keeps running. Resuming it reports the problem until you fix the schedule.
- Share execution slots fairly between task owners: one owner may have at most `scheduler.max_concurrent_runs_per_user` scheduled runs starting or running at a time (default 2, never more than `max_concurrent_runs`; `0` turns the per-owner cap off), and the waiting queue is drained owner by owner, so one owner's backlog never holds back another owner's run. A run that waits longer than `scheduler.queue_timeout_seconds` is skipped, and its history reads "Skipped: it waited too long for a free slot"
- Freeze a task's definition while an occurrence is `queued`, `launching`, or `running`, so a durable occurrence cannot silently pick up a different prompt, thread, or schedule; transitioning a task to paused or deleting it cancels an existing waiting occurrence, while `launching`/`running` work must finish before those mutations are retried and an explicit manual trigger may still wait and run without resuming a paused schedule
- Pause, resume, trigger, inspect history, and delete tasks
- Search task titles or prompts, combined with status/type filters and the current thread scope.
- Execute scheduled work through the normal DeerFlow run lifecycle
- When `channel_connections.enabled: true`, send scheduled task updates to the task owner's connected IM identities (outbox + delivery worker) on apps that support proactive push, which today is WeCom, Feishu/Lark, WeChat and QQ private chat; Settings → Notifications controls proactive updates per connected app, independently of browser notifications and ordinary chat replies. Each occurrence queues at most one message per target: a finished, failed or goal-missed run, the automatic pause after three missed goals, a pause by the agent (its stop condition was met) or the task finishing (all `max_runs` done, `end_at` reached); when several apply, the pause or finish wins and still says how the last run went. A one-time task sends only its run's outcome. The message is queued in the same database transaction that records the outcome, so runs finalized after a crash or a lost lease do not enqueue a duplicate notice for the same target. It reads on its own, in your web UI language (else `channel_connections.notification_locale`): the task title, what happened, a one-line result when the agent replied, and "Open DeerFlow → Scheduled tasks for details.", with no IDs and no links. Plain manual "run now" trials and interrupted runs stay silent, and so do occurrences that end without a finished run (launch error, queue timeout, interrupted by a restart). Channel/transport outages park deliveries without exhausting retries, for up to about a day; platform rejections retry for roughly 15 minutes before settling as `failed`. An identity you disconnect while a delivery is waiting is never pushed to: the row is dropped as `failed`.
- One workspace notice summarizes scheduled tasks that did not finish or were paused. It uses the task’s local time for a single task, and the menu shows a warning sign with the number of affected tasks. The notice follows you between workspace pages and moves above the message box when you open a chat. The notice stays until it is acknowledged and returns at the next refresh if it disappears before then. Dismissing it moves focus to the workspace skip destination, and opening a single task focuses its name.
- Floating scheduled-task notices leave room to scroll to the page’s last controls. Opening the task list from a notice focuses its heading. If dismissal fails, the error appears in the notice and focus stays on its Dismiss button. On a wide screen, the menu stays in place while the Scheduled tasks content scrolls.
- A new scheduled task uses the device’s time zone. You can open Scheduled tasks directly and then move to another workspace page even when the server runs in a different zone.
- Browse execution history in pages of 50; older pages pause automatic refresh, with an explicit return to the latest runs. Counts appear only after a successful read; loading and failed reads are not reported as zero runs.

Derived run summaries omit leading inline `<think>` reasoning before limiting the text, so a long thought does not replace the actual answer in previews or scheduled notices. Original response history and literal tags in the answer are unchanged; previously stored run summaries are not rewritten.

**Filter execution history through the API**

To inspect failures without downloading every successful occurrence, authenticated clients with `threads:read` can request `GET /api/scheduled-tasks/{task_id}/runs?status=failed&limit=50&offset=0` for an owned task. The optional `status` accepts `queued`, `launching`, `running`, `success`, `failed`, `skipped`, `interrupted`, or `unmet`; these are occurrence statuses, so task statuses such as `completed` are invalid (422).

Filtering happens before pagination. `limit` (1–200, default 50) and `offset` (nonnegative, default 0) apply to matching records, ordered by creation time then ID, both descending. Omitting `status` preserves the existing mixed-history array response; no matches return `[]`. The API does not change task execution, and the workspace history UI remains unfiltered.

Current MVP limits:

- No text-only notification jobs
- No channel or GitHub dispatch targets (result push above is not a dispatch target)

Enable background polling with `config.yaml -> scheduler.enabled`. Manual trigger uses the same scheduled-task resource and execution path.

In the task form, switching an hourly, daily, weekly, or monthly schedule to **Custom cron** starts from its current timing, including selected weekdays or day of the month. Switching back to Custom cron after preset edits uses those edits rather than an older expression.

### Tasks of your synths

A scheduled task can also be done by one of your synths. In **New scheduled
task**, choose who does it, then **Once** or **Repeats**, at most once a day.
The synth works on its own, with its instructions, memory, files and connections, and
only its owner sets its times. Each result of a repeating task waits in
**Attention** until you open it.

A task is yours alone unless you switch on **Open to everyone**. Then everyone
who can use the synth can open it and answer its questions, and the first
answer counts. A synth's owner sees that other people's closed tasks exist and
can stop one that is being worked on, but cannot read it. See
[the guide](docs/guide/scheduled-tasks.md#tasks-of-your-synths).

### Control proactive IM notifications

Open **Settings → Notifications → IM notifications** to turn scheduled-task
updates on or off for each connected, push-capable app. Existing connections
keep receiving updates until you opt out. Turning a channel off cancels its
pending and retrying notices, including an explicitly selected group;
turning it on again does not resend the old backlog. Notifications whose
platform delivery already started may still arrive. Chat replies and scheduled
execution are unaffected. All Gateway workers must run the upgraded version
for the preference to be enforced.

WeChat needs a private message after binding to save its current conversation
context securely; an old binding or changed bot token also needs a fresh private
message. QQ requires a C2C/private binding and platform permission to send
proactively. WeChat remains private-only; QQ and WeCom also support explicitly
selected group destinations.
See [setup and delivery limits](backend/docs/IM_CHANNEL_CONNECTIONS.md#proactive-notification-settings).

The same page offers separate **Task & goal run notifications** for completion,
terminal failure and requests for input. These ordinary web/background reminders
are off by default. A pending input request takes precedence over completion;
unmet goal stand-downs stay silent, and IM-originated chats keep their original
reply rather than receiving a second proactive notice. Turning an event off
also cancels its waiting backlog. Messages direct you back to Conversations.
If an ordinary reply breaks off while requesting tools, the conversation
marks it as interrupted. Copying the reply places a notice in your interface
language before the partial answer. The failure reminder, if enabled, omits the
partial reply. Scheduled task notices also omit interrupted replies from their
results. Check earlier actions before asking the agent to continue.

### Optional group notifications

In a task's create or edit form, **Also notify a group (optional)** adds
one chosen group to the existing personal notifications. Add the app bot to the
group, choose its supported channel in the binding panel, then send the displayed
`/connect` command while mentioning the bot in that group. QQ and WeCom require
a name in the binding panel so you can identify the receiving group; the name
travels with the owner-issued binding code and is saved on the connection.
Refresh and select the group by name. Feishu additionally needs `im:chat:read`
to retrieve its group names; every provider needs permission to send proactively.

While the form checks group-notification support, it shows a loading hint and
retains the saved selection.

No group is selected automatically. Clearing the selection stops new group
notices; changing it affects future notices, while already queued notices keep
their original target. A disconnected binding never receives a waiting notice.
The first version is configured through the task form or REST API; conversation
schedule tools keep their existing inputs. See the [group delivery guide](backend/docs/IM_CHANNEL_CONNECTIONS.md#group-notifications).

### Lifecycle, safety caps and stop conditions

- The tasks page and the REST API (`POST` / `PATCH /api/scheduled-tasks`) accept the same per-run goal (`goal_objective`), safety cap (`max_runs`, `end_at`) and stop condition (`stop_condition`) as a conversation. Sending `null` in a PATCH clears any of these four; an `end_at` without a UTC offset is wall-clock time in the task's timezone.
- New or changed one-time `run_at` values and submitted `end_at` values without an offset must exist in the chosen timezone. For these fields, a time skipped by a daylight-saving transition is rejected; choose a valid local time or supply an explicit instant with a UTC offset. Repeated local times keep the earlier occurrence unless an offset selects the later one. Recurring cron schedules keep their existing runtime behavior: a fixed-time occurrence in a skipped local time fires at the shifted time that day.
- A stop condition is the user's "stop when …" rule. It is stored in its own field (migration `0031`), never inside the task instructions. Only when a run starts does DeerFlow append it to that run's message and ask the run to call `stop_scheduled_task` when the rule holds. While `scheduler.tool_enabled` is on, every scheduled run can stop its own schedule, whether a chat or the tasks page created the task; with it off, the run is asked to report a met rule instead of calling a tool it does not have.
- Goal tasks created on the tasks page are now evaluated like chat-created ones, and their runs also receive the saved notes and the previous-run reference.
- Resume computes the next run from now, so a long pause never causes a catch-up run. A one-time task whose time has passed returns `422 once_time_passed` and needs a new time. Resuming an active task changes nothing; pausing a finished task returns `409 task_finished`.
- `max_runs` is a lifetime total of automatic runs; trial runs never count. Reactivating a task whose cap is used up (Resume, or a PATCH that re-arms a finished task's schedule) returns `409 limits_exhausted` unless the same request renews the limit that ran out: a used-up run limit needs a higher `max_runs` or `null`, a passed end time needs a later `end_at` or `null` (a later `end_at` alone does not renew a used-up `max_runs`). `POST /api/scheduled-tasks/{task_id}/resume` accepts an optional `{"max_runs": …, "end_at": …}` body for that (`null` clears a cap; chat-created sub-hourly tasks must keep one). A PATCH that only changes the cap of a finished task saves it and leaves the task finished.
- Goal-check failures (the evaluator failed, or the conversation changed during the check) neither count toward the three-miss automatic pause nor reset it. Changing the goal, the instructions or the stop condition, or adding a note, starts a new count; Resume keeps it.
- While this Gateway process's scheduler is not running, creating a task (including Duplicate) returns `409 scheduler_not_running`, because the task would never run on schedule. `GET /api/features` reports `scheduled_tasks.available`, `running`, `tool_enabled` and `min_interval_seconds`.
- Errors from `/api/scheduled-tasks*` are `{"detail": {"code", "message", "params"}}`; see [`backend/docs/API.md`](backend/docs/API.md#scheduled-tasks) and `contracts/scheduled_task_errors_contract.json`.

### Create schedules in a conversation

Set both `scheduler.enabled: true` and `scheduler.tool_enabled: true`, then restart
Gateway. An authorized interactive turn can use `schedule_task` to create, update,
list, pause, resume or delete tasks, request instructions for a trial run, or save a note. For
example: “Every weekday at 9:00, check release-checklist.md and tell me what is
still unchecked; stop when everything is checked.” The agent describes the
schedule, next run and stop condition in plain words. Open
`/workspace/scheduled-tasks` for authenticated task controls.

- **Which tasks a conversation manages.** The tasks created in it, and, in a run
  conversation (the chat a scheduled run posted into), the task that run belongs
  to: “pause this” or “move it to 10:00” work there too. This applies only to
  turns you send. A scheduled run itself can only pause its own schedule with
  `stop_scheduled_task`.
- **Edits keep the task.** Changing the time, instructions, goal, stop condition
  or safety cap is an `update` of the same task, so its ID and run history stay.
  `resume` restarts a paused or finished task without a catch-up run. When the
  cap is used up, the agent asks how to renew the limit that ran out (a higher
  `max_runs` or none; a later `end_at` or none) and sends that with the resume.
- **Timezone.** A zone you name wins. Otherwise a new task uses the browser
  timezone the web app sends with each message (`context.client_timezone`, read
  only for this), and the result says which zone was used. Intervals and
  one-time times with a UTC offset need no zone; for a cron schedule or a local
  one-time time with no known zone (for example from IM), the agent asks. Edits
  keep the saved zone; the browser zone never changes an existing task.
- **Where results appear.** Each run posts its result in a new chat of its own,
  titled “{task} · {local time}”, or in the originating chat when the task runs
  there. When the schedule is paused by the agent, is paused automatically or
  finishes, the originating chat shows one line where the conversation stood,
  with a link to that run or to the task; nothing else is posted back to it.
  The line stays after the task is deleted. A run chat shows the task
  instructions as one collapsed “Task instructions” block under the run's
  header instead of a long user message.
- **Language.** The agent writes the title, instructions and stop condition in
  your language, and scheduled runs answer in the language of the instructions.

New tasks default to a fresh conversation for each occurrence. A configured
`goal_objective` applies only to that occurrence: success does not stop a
recurring schedule. The running agent can request `stop_scheduled_task` for its
own schedule when your stop condition has been met; the request takes
effect during terminal finalization. `max_runs` counts automatic launches only,
and `end_at` provides a deadline. Either end condition takes precedence over a
pause request. Tool-created sub-hourly schedules require an end condition; each
owner may keep at most 20 live tool-created tasks, including paused tasks.

An unmet occurrence is recorded as `unmet`, distinct from an execution failure.
Three eligible automatic unmet occurrences pause a recurring task. A run
that delivers an interrupted tool-call notice counts as a miss because the
planned actions in that reply did not run, even if no current verdict could be
saved. Task history summaries and notifications omit the interrupted reply.
Accepted success resets the streak,
including a success relying on disclosed assumptions. Manual trials, runs
with an interrupted or failed status, external waiting and goal-check failures
do not advance it. Resume retains the streak, so another eligible unmet occurrence can
pause the task again. Connected IM apps with proactive push receive one notice
per occurrence through the same durable outbox (goal missed, auto-paused, paused
by the agent, finished); plain manual trials stay silent.

You can ask the agent in a conversation that manages the task to save an
explicit note for future runs (at most 10 notes of 500 characters). Fresh
recurring runs may read the previous executed occurrence through opt-in
`read_conversation`, with the same owner and read-permission checks. This
provides a source reference, not an automatic summary or a post-back into the
originating chat.

To start a trial, open `/workspace/scheduled-tasks` and choose **Run once now** for the task. A request in chat returns instructions for that action; its wording alone does not dispatch a run. The action uses the existing authenticated, owner-checked endpoint; an already waiting run is not duplicated. A trial does not count toward `max_runs`.

A goal occurrence can use up to nine agent turns, with an evaluator request after
each. Evaluator requests and provider-reported tokens are included in run usage;
missing usage makes the corresponding cost estimate unknown. `token_budget`
limits the main graph and is checked after model calls; evaluator usage is
additional, so it is not a strict whole-run or dollar limit.

**Goal evaluation upgrade:** existing scheduled, webhook and autonomous goal
runs can accept disclosed low-risk, reversible assumptions and record
`relied_on_assumption` in their verdict. Interactive goal evaluation remains
strict. This policy also applies when conversation schedule tools are disabled;
it does not authorize sensitive actions or substitute for user authorization.


Scheduled runs and tasks use `scheduler.recursion_limit` in `config.yaml` (default `1000`, matching the web UI's interactive budget). Values above `max_recursion_limit` are clamped. This field is read when the run starts, so the next one picks it up without a Gateway restart. A task that uses it up stays open, and its page says so.

When a scheduled occurrence reaches its configured time limit, its failed outcome
and timeout explanation remain in the history even if the worker reports a late
completion. An occurrence that finishes before the timeout keeps its own outcome.
Stop is attempted immediately and retried after 5, 15 and 30 seconds (four attempts
per scheduler instance, each with a ten-second deadline). A Stop acknowledgement
does not confirm worker cleanup. The timed-out occurrence continues to hold its
execution slot and thread until its owner confirms that the worker task is done;
other free slots remain usable. History exposes `execution_retirement_pending`.
Missing local workers, store errors and scheduler restarts keep the hold. An
unconfirmable owner loss can therefore reduce available capacity indefinitely.
After independently verifying termination of the old worker and its sandbox, an
operator can use `ScheduledTaskRunRepository.confirm_execution_retirement(id,
run_id=...)` to release the exact hold without rewriting its timeout history.
This uses existing lease fields and requires no database schema migration.

The background scheduler is single-instance by default. For a multi-pod deployment, set `scheduler.multi_instance: true` and use shared Postgres, `run_ownership.heartbeat_enabled: true`, and `run_events.backend: db`; startup and periodic recovery then preserve live peer runs, atomically return expired launch claims to the queue, take over only expired run leases, and fence stale launch writes. `max_concurrent_runs` is a shared global cap across Pods for `launching`/`running` occurrences and pending timeout retirement; waiting `queued` rows do not consume it. Without those settings, enable the scheduler on exactly one Gateway pod. These scheduler fields are startup-only; restart all Gateway Pods together when changing them.

### Preview cron occurrences through the API

Authenticated clients with `threads:read` can call `POST /api/scheduled-tasks/preview-cron` before creating a task:

```json
{"cron":"0 9 * * 1-5","timezone":"Asia/Shanghai","count":3,"start_at":"2026-09-12T00:00:00Z"}
```

The response contains normalized `cron`, `timezone`, the effective UTC `start_at`, and `occurrences` with UTC `run_at` and offset-bearing `local_time`. In this example the first occurrence is `2026-09-14T01:00:00Z` / `2026-09-14T09:00:00+08:00`.

`count` is an integer from 1 to 10 (default 5). `start_at` must include a timezone; omit it to capture server time once. Cron expressions use the scheduler's five-field syntax (maximum 256 characters); timezone names are at most 128 characters. Invalid inputs or schedules without the requested future occurrences return 422. Preview shares the scheduler's DST behavior, creates no task, thread or run, and does not reserve execution. This is an API capability; the workspace form does not yet display these occurrences.

### Upgrade Notes

- Occurrence ordering applies to rows admitted by upgraded Gateway instances, which project only sequenced occurrences onto the parent task and defer recovery while any occurrence is still live, whichever instance admitted it; a task whose history is entirely unsequenced keeps the previous timestamp ordering until its first sequenced admission. During a rolling upgrade, rows admitted by pre-upgrade instances are projected by those instances themselves, as before the upgrade, and the ordering guarantees hold once every Gateway writer runs the upgraded version. Existing history is not backfilled; the upgrade does not reconstruct past order or repair historical counts.
- Before upgrading a deployment with `GATEWAY_WORKERS > 1` and `scheduler.enabled: true`, either keep the scheduler on exactly one Gateway worker or configure `scheduler.multi_instance: true` with shared Postgres, `run_ownership.heartbeat_enabled: true`, and `run_events.backend: db`. The upgraded Gateway rejects the unsafe combination at startup instead of starting silently.
- In multi-instance mode, `scheduler.max_concurrent_runs` is a cluster-wide execution cap, not a per-Pod cap. It includes `launching`, `running` and pending timeout retirement, so capacity does not multiply with the number of replicas; durable waiting rows remain outside the cap.
- `scheduler.multi_instance` and the related scheduler, ownership, and run-event settings are startup-only. Apply changes with a coordinated restart of all Gateway Pods; changing the ConfigMap alone does not activate multi-instance recovery.

## Terminal Workbench (TUI)

`deerflow` is a terminal-native workbench for people who live in the shell. It runs **embedded** over `DeerFlowClient` — no Gateway, frontend, nginx, or Docker required — while honoring the same `config.yaml`, checkpointer, skills, memory, MCP, and sandbox settings as the rest of DeerFlow.

Parallel synchronous stdio MCP calls use independent sessions on their own event
loops. They do not cancel each other's connections, but they do not share
server-side state; session reuse requires the same loop. See the
[MCP session notes](backend/docs/MCP_SERVER.md) for details.
Manually managed event loops must drain pending session owners before closing;
the normal `asyncio.run()` path does this automatically.

![DeerFlow TUI](docs/tui/tui-preview.svg)

```bash
uv pip install 'deerflow-harness[tui]'        # optional 'textual' dependency

deerflow                                      # launch the terminal UI (TTY required)
deerflow --tui-transparent                    # use the terminal's default background
deerflow threads list                         # list recent local conversations
deerflow threads list --json --limit 5        # show up to five as one JSON document
deerflow --continue                           # resume the most recently active conversation
deerflow --resume=THREAD                      # resume by full id or exact recent title
deerflow --print "summarize this repo"        # headless one-shot answer to stdout
deerflow --json  "hello"                       # headless newline-delimited StreamEvents; failure -> one {"type": "error"} record, exit 1
deerflow --recursion-limit 250 --print "task" # override the headless agent-loop limit
```

Headless `--print` and `--json` exit with status `1` when the run fails, including provider errors returned as fallback messages. `--print` still writes the fallback text to stdout; `--json` appends a terminal error record.

A keyboard-driven chat surface with a streaming transcript (Markdown-rendered answers), compact tool-activity cards, a `/` slash-command palette, display-only `/clear`, `/goal` goal management, `/model` and `/threads` pickers, input history, PageUp/PageDown transcript navigation, and `Esc` / `Ctrl+C` interrupt. The composer preserves line breaks and indentation in pasted code, stack traces, and multi-paragraph prompts; `Enter` sends the complete document. Transcript refreshes preserve your reading position after you scroll upward and resume following new output when you return to the bottom. `/clear` removes rows from the current terminal display without deleting the thread or its persisted conversation; `/new` and `/clear` ask you to wait during an active run instead of resetting in-flight display state.

When you quit the terminal or a single command ends, it waits up to
`memory.shutdown_flush_timeout_seconds` (30 seconds by default) to save pending
memory updates. If saving fails or times out, a warning goes to stderr. The
answer and exit status stay the same.

The terminal runs locally. Use the Web UI for signed-in conversations.
With unified SQLite or PostgreSQL storage, the terminal saves a record under
the local `default` user on the first message or goal. It verifies that record
before resuming a conversation. An unavailable conversation leaves the
prompt unsent. The memory backend keeps history only in the current session.
With a separate legacy `checkpointer` and either store persistent, the terminal
keeps new chats in private memory and disables resume. See the
[terminal storage guide](backend/docs/TUI.md#which-conversations-are-available).

TUI slash commands accept Unicode whitespace before their arguments, including
spaces, tabs, line breaks, and nonbreaking spaces. A separator closes the slash
palette so Enter submits the composed text. Pasted skill tasks can start on the
next line; their internal line breaks and indentation are preserved.

During an active run, `/resume`, `/threads`, and `/switch` ask you to wait before
switching conversations. An invalid `/resume` reference displays an error without
closing the TUI or changing the current conversation.
After an interrupt, late stream actions from the previous run cannot change the
next run's display or status, even when both prompts use the same conversation.
A tool call already in progress still finishes, so until it does a new prompt in
that conversation is held back with a notice instead of racing it; `/new` and
`/resume` stay available. A late spinner tick during shutdown is safely ignored. Quitting waits for that step as well and closes the TUI
once it finishes; press `Ctrl+C` again to quit at once without saving it.
If a run cannot start, the TUI reports an error and returns to idle so you can retry.
A message that is held back or cannot start stays in the composer, so `Enter` resends it.

At the last composer row, `Down` leaves an unsent draft untouched unless you are
browsing input history; after recalling history, it moves forward to restore your
saved draft.

At the first composer row, `Up` also leaves the draft, cursor, and undo history
untouched when no input history is available.
Recalling identical history text or a saved draft also preserves the cursor and
undo history.

Thread visibility and title updates remain best-effort. If a database update times out,
the TUI requests cancellation of the pending update; already committed writes are not rolled back.

See [backend/docs/TUI.md](backend/docs/TUI.md) for the full guide.

## Documentation

- [Contributing Guide](CONTRIBUTING.md) - Development environment setup and workflow
- [Configuration Guide](backend/docs/CONFIGURATION.md) - Setup and configuration instructions
- [Architecture Overview](docs/ARCHITECTURE.md) - Technical architecture details
- [Backend Architecture](backend/README.md) - Backend architecture and API reference

## ⚠️ Security Notice

### Improper Deployment May Introduce Security Risks

DeerFlow has key high-privilege capabilities including **system command execution, resource operations, and business logic invocation**, and is designed by default to be **deployed in a local trusted environment (accessible only via the 127.0.0.1 loopback interface)**. If you deploy the agent in untrusted environments — such as LAN networks, public cloud servers, or other multi-endpoint accessible environments — without strict security measures, it may introduce security risks, including:

- **Unauthorized illegal invocation**: Agent functionality could be discovered by unauthorized third parties or malicious internet scanners, triggering bulk unauthorized requests that execute high-risk operations such as system commands and file read/write, potentially causing serious security consequences.
- **Compliance and legal risks**: If the agent is illegally invoked to conduct cyberattacks, data theft, or other illegal activities, it may result in legal liability and compliance risks.

### Gateway Admin Is Equivalent to Code Execution

An admin can register stdio MCP servers, which run commands inside the Gateway
container. The API restricts them to an allowlist (`npx`, `uvx` by default,
extended via `DEER_FLOW_MCP_STDIO_COMMAND_ALLOWLIST`) and rejects arguments and
environment variables that would evaluate arbitrary code. That is defense in
depth, not a boundary: these launchers exist to fetch and run remote packages,
so **treat Gateway admin as equivalent to code execution on the host** and grant
it accordingly.

### External Chat Message Roles

Gateway run requests and manual thread-state updates reject client-supplied
`system` / `developer` messages with HTTP 400, including equivalent serialized
message forms. Ordinary chat, attachments, and assistant/tool history replay
remain supported. Session or PAT authentication does not grant system-prompt
authority; trusted internal run producers retain that ability.

This check prevents new role injection; it does not rewrite existing
checkpoints. If an older version accepted an injected system message, use a
fresh thread or have an operator review and clean the affected state. Restarting
the service does not remove persisted instructions, and restoring an older
checkpoint can restore them.

For local verification, run `python backend/tests/poc_external_system_message_injection.py --help`.
The same opt-in PoC supports `--expect vulnerable` on an isolated old revision
and `--expect blocked` after the fix. Its help includes PAT creation, thread-ID
selection, browser follow-up, and the distinction between persistence and model
obedience. Use a fresh disposable thread for each run; the test appends messages.

On an isolated unfixed checkout, `--expect vulnerable` demonstrates acceptance
only when the request returns 200 and the exact injected message remains in the
checkpoint as `type=system` across a normal follow-up. A marker in a web answer
is model-dependent and is not evidence by itself that the role was promoted.
After applying the fix, run the same script with `--expect blocked`: it requires
the specific role-rejection 400, an unchanged checkpoint, a successful ordinary
follow-up, and absence of the rejected message IDs. Other 400 responses and
authentication, conflict, or server errors are inconclusive rather than passes.

The PoC does not clean up automatically. When verification is complete, delete
the disposable chat with the web sidebar's delete action and revoke the
short-lived PAT if one was created. Restarting the service does not remove a
persisted injected instruction.

### Deployment Defaults

The Docker stack publishes its entry port on `127.0.0.1` only, and local
`make dev` / `make start` bind nginx, the Gateway, and the frontend to loopback,
matching the local-trusted-environment model described above. To reach it from
another machine, set `BIND_HOST` in `.env` (e.g. `BIND_HOST=0.0.0.0`) — and only
after putting the security measures below in place. Local runs apply `BIND_HOST`
to nginx on port `2026` only; the Gateway and frontend stay on loopback behind
it.

**Complete first-run setup before the host becomes reachable.** A fresh
instance has no accounts yet, so create the admin account through `/setup`
immediately after starting any deployment that is not loopback-only.

### Security Recommendations

**Note: We strongly recommend deploying DeerFlow in a local trusted network environment.** If you need cross-device or cross-network deployment, you must implement strict security measures, such as:

- **IP allowlist**: Use `iptables`, or deploy hardware firewalls / switches with Access Control Lists (ACL), to **configure IP allowlist rules** and deny access from all other IP addresses.
- **Authentication gateway**: Configure a reverse proxy (e.g., nginx) and **enable strong pre-authentication**, blocking any unauthenticated access.
- **Network isolation**: Where possible, place the agent and trusted devices in the **same dedicated VLAN**, isolated from other network devices.
- **Stay updated**: Continue to follow DeerFlow's security feature updates.

## Contributing

The [contributing guide](CONTRIBUTING.md) covers development setup and the pull request workflow.
Mark a draft ready for review to start its required checks. Open **PR gate** in the
Checks tab to see the result. The [testing guide](CONTRIBUTING.md#testing) explains
which changes run the full suite.

Backend `make test` runs four duration-balanced shards concurrently and reports
failure if any shard fails. Use `make test TEST_JOBS=1` to run the shards sequentially.
It excludes live external-API and blocking-I/O coverage.
Run `cd backend && make test-blocking-io` for strict blocking-I/O checks.
Maintainers can run the real `DeerFlowClient` suite with `cd backend && make test-live`.
This command requires a valid root `config.yaml` and API credentials.
It can incur API costs and create local sandboxes, artifacts, or files.
Direct pytest runs additionally require `DEER_FLOW_RUN_LIVE_TESTS=1`.

Regression coverage includes Docker sandbox mode detection and provisioner kubeconfig-path handling tests in `backend/tests/`.
Backend blocking-IO diagnostics are available from the repository root with
`make detect-blocking-io`: it statically scans backend business code for
blocking IO that may run on the backend event loop, prints a concise summary,
and writes complete JSON findings to `.deer-flow/blocking-io-findings.json`.
The JSON includes compact review records with `priority`, `location`,
`blocking_call`, `event_loop_exposure`, `reason`, and `code`.
Gateway artifact serving now forces active web content types (`text/html` and XML documents such as `.xml`, `.xhtml`, and `.svg`) to download as attachments instead of inline rendering, reducing XSS risk for generated artifacts.

Frontend route asset budgets can be checked with `cd frontend && pnpm
perf:check`. The command measures `/login` from a normal production build, then
performs a production static-demo build for the fixture-backed workspace routes.
It measures the unique JavaScript and CSS referenced by representative routes
and writes the detailed result to `.next/performance-results.json`.

### Script workflows (optional extension)

The [script workflows extension](examples/deerflow-extension-workflows/README.md)
adds inspectable JavaScript orchestration through full AgentRuns, background launch,
bounded parallel execution, progress, retained results and cancellation. It is
disabled by default and requires a POSIX Gateway and operator-authorized Agent
references. Versioned definitions, retained step outputs, live-process pause/resume
and authenticated human checkpoints support staged inspection reports. Confirmation
binds the exact retained output or captured file version (SHA-256); preview and
downstream reads use the same immutable bytes. Each child retains host-generated
assembly evidence for its resolved instructions, model, tools and Skills.
Cancelling a recoverable workflow continues child cleanup even if the requesting browser disconnects.
After a Gateway restart, sign in and select **Recover workflow** to recover a compatible run using retained results and exact-version approvals. Uncertain child admissions require reconciliation; they are never automatically retried. Recovery requires unchanged runtime/configuration and durable Gateway storage. The optional PostgreSQL mode supports cross-Gateway controls and session-authorized takeover after lease expiry, with fenced child admission and shared limits; see the extension deployment contract. Expired cancellations can be taken over for cleanup even at workflow admission limits. Definitive pre-admission permission/configuration rejection releases child capacity; uncertain admissions retain their reservations. SQLite remains single-Gateway. The [deployed acceptance and delivery boundary](examples/deerflow-extension-workflows/README.md#deployed-acceptance-and-delivery-boundary) documents real two-Gateway fault tests, session-authorized takeover, and the still-open reconciliation API/UI. There is no hard monetary budget. Workflow deadlines and child-observation timeouts are
reported separately from uncertain admission. Accepted launches retain their request
identity across inspection refresh failures, with a separate inspection retry action. A runnable example, installation steps
and QuickJS source-build prerequisites for other Python/CPU combinations are included.

## Evidence-based agent decisions

Tool-result and model-error policies use producer metadata, native exit status, actual exception types and structured HTTP/provider fields. Page titles, quoted errors and words such as “timeout” or “no results” do not establish a failure category or permanent tool unavailability. Browserless passes the target HTTP status in the tool artifact; providers without that evidence preserve page text without guessing from it. Repeated-call and resource budgets still apply.
File reads report actual failures and truncation at the producer; producer-stamped successful reads preserve document examples, including text beginning with `Error:`.
For stamped text results, the model receives a JSON object separating reported execution status from `content`, with whitespace preserved by JSON escaping. Checkpoints and tool receipts retain the original result. This exposes existing status to providers that omit message metadata; it does not validate the document's claims or guarantee the model's final answer.

OpenAI connection and timeout errors use the configured `llm_call.retry_max_attempts` budget (default: three total attempts). Other OpenAI `APIError` failures without usable status or error code receive at most one retry, within that configured ceiling.

Memory extraction preserves short context-dependent replies and durable facts that mention uploads. Keeping these turns can increase extraction batch size and LLM use. The extractor distinguishes lasting user information from transient file availability using conversation context; lexical matches do not confirm a stored fact.

Receipt verification resolves cited receipt identifiers and anchors. It does not verify the truth or completeness of an uncited narrative; a report with no receipt citations is shown as unverified. Interaction guidance asks for clarification when consequential information is missing and otherwise permits stated assumptions and independent progress. Bundled research, consulting, initialization and creative skills adapt their examples and workload to the user's request rather than prescribing an answer or fixed interview/search quota.

Deferred MCP tools become available through explicit `tool_search` selection; routing keywords are advisory. Chat requests to trial a scheduled task return owner-checked instructions. Use the authenticated **Run once now** action on `/workspace/scheduled-tasks` to dispatch the trial.

## License

This project is open source and available under the [MIT License](./LICENSE).

## Acknowledgments

DeerFlow is built upon the incredible work of the open-source community. We are deeply grateful to all the projects and contributors whose efforts have made DeerFlow possible. Truly, we stand on the shoulders of giants.

We would like to extend our sincere appreciation to the following projects for their invaluable contributions:

- **[LangChain](https://github.com/langchain-ai/langchain)**: Their exceptional framework powers our LLM interactions and chains, enabling seamless integration and functionality.
- **[LangGraph](https://github.com/langchain-ai/langgraph)**: Their innovative approach to multi-agent orchestration has been instrumental in enabling DeerFlow's sophisticated workflows.

These projects exemplify the transformative power of open-source collaboration, and we are proud to build upon their foundations.

### Key Contributors

A heartfelt thank you goes out to the core authors of `DeerFlow`, whose vision, passion, and dedication have brought this project to life:

- **[Daniel Walnut](https://github.com/hetaoBackend/)**
- **[Henry Li](https://github.com/magiccube/)**

Your unwavering commitment and expertise have been the driving force behind DeerFlow's success. We are honored to have you at the helm of this journey.

## Star History

[![Star History Chart](https://star-history.dera.page/svg?repos=bytedance/deer-flow&type=Date)](https://star-history.dera.page/#bytedance/deer-flow&Date)

The owner can abandon an obsolete pending lifecycle operation once the host confirms that the exact captured environments are fenced. The intent and original actor remain recorded. The synth stays paused until the owner resumes it. Existing-chat legacy uploads, browser and sidecar actions require a positive unbound lookup.

### Runtime product and provider identity

A read-only Gateway payload can supply product and provider names, PNG marks,
a browser icon and support link to the same application build. See the
[runtime contract](docs/RUNTIME_PRODUCT_IDENTITY.md) for schema, ownership, legacy
compatibility, restart behavior and explicit unavailable states. Tenant material
remains authenticated.

The sidebar shows only the product’s branding. Its logo stays at the top.
Only administrators receive provider details and custom About text from
the Gateway’s feature endpoint. Sign-in and setup show the product alone.
Once a workspace has read the support address, administrators can also use
it during connection problems and page errors.
Operators can [replace the About content](docs/RUNTIME_PRODUCT_IDENTITY.md#operator-authored-about)
with their own Markdown.
The browser tab uses the product name. Authenticated workspace content reads the
customer name and other optional fields from the [tenant bundle](docs/TENANT_PRESENTATION.md).

Business-report HTML and PDF use the exported product name and optional logo.
This leaves the report company unchanged. See the
[offline report contract](docs/OFFLINE_REPORT_PRODUCT_IDENTITY.md) for export,
sandbox mounts, digest admission and format compatibility.

Native and remote file tools distinguish provider read failures from actual file
contents. A file beginning with `Error:` remains data; a failed SDK read reports
an error status and does not create a successful read receipt.

The workspace menu opens over the page below 1024 px and uses a 288 px column
on wider screens. Its account row opens Settings, data export, About and sign out.

The [conversation API](docs/CONVERSATION_PAGES.md) can page through a synth’s
chats in their original order and track replies from other people separately
from updates to your work.
The same API offers a grouped search across chats, tasks, file names,
people and synths. Clients can request another page for just one group.
