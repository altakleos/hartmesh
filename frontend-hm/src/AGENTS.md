### Data Flow

The synth waiting line uses `synth_start` intervals. Match completion by run
and sequence. Display the current notice above any active tool heading and
resume the heading on completion. Ordinary chat keeps its ordered stages.

Localize stream 5xx retries with status. Preserve agent and storage refusals,
drafts, pending/view fences and upload notice ownership. Only admission or
the SDK callback reports a generic send error, once. Never log raw bodies.

Keep clients and assets here independent of upstream. Share contract fixtures
in `contracts/`. Channels uses server order, user-scoped tab receipts and
separate admin actions. Recheck both lists after ambiguous removals.

Fail closed on missing, malformed or failed storage and Telegram discovery.
Explain unavailable Telegram actions. Clear bot tokens after each request.
Map scheduled-task refusals through the tested locale table. Show server detail
for designated cases or fallback. The editor shares these messages and the
workspace navigation guard. Preview custom expressions on the server. Preserve
interval schedules and omit chat-defined limits on unrelated edits.
Use message `deerflow_scheduled_origin` for cards and thread `deerflow_origin`
for menus. Filter scheduled launches only in Recent chats.
Warm chat options with the list. Handle import failure at the opener.

File refusals prefer `code`, then `reason`. A nested 503 keeps its readiness
reason. Keep localized readiness/support and account retirement;
no customer-facing storage notice exposes byte capacities or pool terminology.

1. Optional composer helpers such as `core/input-polish` can rewrite the local draft before submission, and `core/voice-input` can transcribe browser microphone input into that same local draft; confirmed user input then flows to thread hooks (`core/threads/hooks.ts`) → LangGraph SDK streaming
2. Stream events update thread state (messages, artifacts, todos, goal). The main thread stream uses the LangGraph SDK's `throttle: true` mode so updates received in the same macrotask coalesce before React is notified; do not replace it with a numeric delay without validating the SDK's trailing-debounce behavior on a continuous stream.
   File-tool artifact auto-open work must run in an effect with timer cleanup; never schedule timers while rendering streamed `write_file` or `str_replace` updates.
   `ThreadState.artifacts` remains the authoritative artifact list. The artifacts provider persists panel UI state (`open`, selected path, and a refresh bootstrap cache) in session storage scoped by user and thread; legacy entries without an owner are ignored. An initial empty stream value must not overwrite restored state before history finishes loading.
   `core/threads/stream-state.ts` names the four keys this app renders from thread state — `title`, `artifacts`, `todos`, `goal` — and a client that merely _opens_ a conversation never sees a `values` frame carrying them. Its one state read is `POST .../history` (`fetchStateHistory: {limit: 1}`), whose `values` is a narrow projection, so a key missing there is blank on every fresh session — session storage hides it on a same-tab reload, not in a new tab or on another device. Omitting them hides artifacts, inline images, report downloads, todos and even goals that still drive continuation turns. `goal` and `todos` are emitted only when set: a literal `goal: null` reads to `useActiveGoal` as an answer from the server and clears a local override. Do not read a new key from `thread.values` without adding it to that projection — `tests/unit/core/threads/history-contract.test.ts` fails if you do, because the mocked e2e writes its own history body and would otherwise pass either way.
   Formal artifact content is refreshed once when the run finishes; transient `write-file:` previews remain message-driven.
   The detail view exposes explicit editing only for an already-opened formal UTF-8 text artifact under `/mnt/user-data/outputs`. Drafts stay in provider memory until Save so switching right-side panels cannot discard them, render in Markdown/HTML preview, and are protected from remote refreshes by the loaded SHA-256 revision. Saving is disabled during an active run; a changed revision preserves the draft and surfaces a conflict instead of overwriting agent output.
   Regular artifact text loads request at most the first 1 MiB through an HTTP
   byte range. A truncated preview must stay lightweight and expose an explicit
   full-file action; do not mount CodeMirror for that artifact until the user
   requests and receives the complete content. The Gateway retains range
   ownership and returns 206/416 through `FileResponse`.
3. `useThreadHistory` loads persisted conversation pages. Before changing history
   loading, message order, compaction rescue, optimistic messages or message
   identity, read [core/threads/AGENTS.md](core/threads/AGENTS.md).
4. Stop retires and normalizes abort before admission. Once admitted, await reconnect cancellation (`wait=1`) before SDK Stop. Keep the composer busy until drain. On failure keep the stream, show the error and refetch once. Account-key Queue/Steer. Keep uncertain IDs until 409. Join runs fetched since view open and save reconnect pointers. [Queued files](../../backend/docs/API.md#submit-an-input-while-a-web-run-is-active).
5. TanStack Query owns server state. Each mounted provider owns its QueryClient.
   Keep settings in localStorage. Save only explicit model picks (`core/models/pick.ts`).
   On user or permission changes AuthProvider remounts children, discards
   queries and isolates late callbacks. Logout unmounts private UI before
   clearing the cookie. Ignore stale auth results after logout or a newer probe.
   Session checks retain the verified account and drafts on transport, 5xx or
   invalid-body failures. A second failure after two seconds shows the status.
   Both API clients and browser network events can prompt checks. Throttle these
   to ten seconds, poll during outages, and validate users with `userSchema`.
   Three consecutive session 401s end an outage session. The shared helper
   defers its redirect during the outage. Scope changes fence old checks.
   Workspace-level FileActionLifetimeProvider retires Files/Shared batches,
   deletion, key-update follow-ups and filename toasts in the commit that
   replaces or unmounts the account subtree. Navigation keeps batches and
   Undo alive. Deletion and key mutations use its abort signal, including SDK
   retries. Retired actions cannot issue requests under another session;
   aborted responses cannot redirect to login.
   Personal file deletion uses the revision from the opened selection.
   A background refresh cannot replace it. A changed-file refusal requires
   reopening and reading the selection again.
   Feature discovery uses one `["features"]` query per QueryClient. Branding,
   browser, MCP tasks, subagent batches, workspace presentation and Agents API
   hooks select from its raw response and share two retries; mount/focus still
   refresh stale data. Keep their own unknown/error defaults: branding waits,
   optional capabilities stay disabled, technical screens stay hidden, and
   Agents API keeps its last-known fallback. Token counts need the technical
   screens too: the list of models is not read again. Do not split the transport cache
   by selected field or introduce a module-global feature cache.
   Provider support can use the authenticated response's `branding.provider`.
   Workspace text uses the product identity. The document title suffix uses the
   public product name after feature discovery has answered.
   Blocking pages use public provider identity. The workspace's initial-session
   warning shows support immediately, and the loading gate offers it after five
   seconds. Route errors keep the group identity when its layout mounted.
   Successful key save/removal invalidates models while the workspace is active,
   even after Settings closes. Test key never persists credentials; draft/editor
   changes retire probes, and unmount retires probes, status/history and UI
   callbacks. Picker and submission share model fallback; an authoritative empty
   catalog preserves the draft and prevents sending.
   Settings > Connections > Add by address MCP switch calls the targeted `PATCH /api/mcp/config`
   mutation and holds the switches until its answer. The row shows a refusal,
   with the backend `detail` of a 4xx; `["mcpConfig"]` is read again either way.
   Server management uses targeted `POST /api/mcp/config/servers`,
   `PUT /api/mcp/config/server`, and bodyless
   `DELETE /api/mcp/config/servers/{server_name}` mutations. Delete names are
   percent-encoded, including legacy empty and slash-containing names; every
   write puts its answer in `["mcpConfig", …]`, then invalidates it without waiting.
   The remote form edits the complete masked definition. Preserve existing header
   spelling and the exact mask. Check only a saved name and render fixed result codes.
   Services whose set-up answer has `app` can sign in with the provider's app:
   Details and the steps of an own app share one `ActionDialog` (`view`), so that
   Back leaves both; questions stand over it. Removing the own app is offered
   only while the provider's is `open`. Without `app` the row stays as it was.
   Offer a sign-in only by `signInOpen`, `canReconnect` and `signInAgain`.
   `stopsSoon` has the mark of a broken connection. A refusal at a connection that
   still works takes its words from `againRefusals`.
   Agent connection queries are account-, permission- and generation-scoped.
   Viewer rows have a name and no host. Confirm a grant against the current
   manager row and chat-member count, then refetch after either write outcome.
   Instance human rows require the same thread, run, package, requester and message ID
   in the host-issued run receipt before resolving an origin label.
   Current-chat MCP background tasks use `core/background-tasks`: the header
   trigger is hidden for new/mock/static-demo threads and unless `/api/features`
   reports the startup-scoped `mcp_tasks` capability; the list query is disabled
   while that capability is unavailable, so default-disabled and memory-backend
   deployments never poll an endpoint that cannot serve tasks. It lists at most
   20 local task records, refreshes every 3 seconds while any task is active
   (15 seconds otherwise), fetches bounded task details only while a user expands
   a card, and cancels through the thread-scoped local-ID endpoint. The expanded view
   shows result/preview, artifact metadata, input requests, and the latest poll,
   notification-delivery, or cancellation error without exposing the persisted remote handle. A
   persisted cancel request remains "Cancelling…" only while the task status is
   still active; if remote cancellation keeps failing, the active card remains
   expandable and shows the attempt count plus the latest bounded error while
   the backend continues retrying. Notification delivery failures expose their
   bounded error and attempt count; retryable failures use backend backoff,
   while a permanent rejection or exhausted five-attempt budget is shown as
   stopped rather than implying that retries will continue.
   Explicit durable native-subagent batches use `core/subagent-batches` and
   `ThreadSubagentBatches`. `/api/features` reports SQL-repository availability
   separately from the startup worker. A running worker exposes the trigger on
   both default and Custom Agent chat pages; a stopped worker keeps threads with
   durable history visible in read-only mode for inspection and JSONL export,
   while deployments with neither a worker nor history keep the trigger hidden.
   The panel renders bounded progress and incrementally paged item previews, controls pause/resume/cancel,
   retries failed items, and exports JSONL. Agent job notices use the owner-visible
   follow-up state, deadline count and stop reason. Refresh that state when an
   instance turn ends so a new job's busy notice can appear before idle polling.
   Worker-dependent mutations stay
   disabled in read-only history mode, and persisted progress is normalized to
   a bounded percentage before reaching the UI primitive. Item pagination uses a
   fixed page size and an explicit load-more control; full results remain available
   only through JSONL export. The panel must not infer batch mode from prompt text
   or inject the complete result set into chat state.
   Settings > Subagents reads one catalog for built-in, config, and managed
   definitions. Only administrators see managed-definition mutation controls;
   Custom Agent settings consume the same query and preserve stale selected names
   as removable "missing" entries instead of silently widening the allowlist.
6. Components subscribe to thread state and render updates

`ConversationHeader` owns the one-row bar and the action dialog for ordinary,
Custom Agent, and synth routes. Its title and More button open the same dialog
and restore focus to the initiating button. Optional rows retain the feature
and permission checks of their panels. Keep the transcript and composer in
flow below the bar. The bar does not fetch token usage to display a gauge.

Settings skill uploads reject archives larger than 100 MiB before starting the
request and disable the hidden file input while an install is pending. The API
client preserves structured SkillScan findings on `SkillRequestError`, and the
settings page renders a compact file/rule/line summary so security rejections
remain actionable; a proxy-generated 413 is mapped to the localized size error.

`core/messages/run-duration.ts` folds `turn_duration` and `turn_outcome` after the run's last visible group. Keep both through history/live merges. A stored unfinished outcome suppresses completion time, including the temporary client duration. The main conversation surfaces show elapsed time during a run and a persistent
inline status for an incomplete reply. The stream hook ties live stop and
reconnection state to the admitted run and visible prompt so a later message
cannot relocate the notice. Other message-list surfaces can still show wall-clock
duration. The initial conversation screen bounds metadata, checkpoint and
message-history reads and replaces the composer with one reload notice on failure.
Within that bound, `useThreadHistory` reads a page again only after a lost
request or a 502/503/504.

Within each thread, a run's last assistant bubble owns its workspace-change
card (`core/messages/workspace-change-anchor.ts`). Status and duration can
follow any group. Reply actions follow the latest visible answer or files.
Copy uses the whole turn. Only the newest reply offers Ask again, with localized
refusals. Replay and branching use the final assistant ID even for empty messages.

Scope pre-admission errors to the current route and retry through the same form.
Restore hidden sent text above any newer draft in the same conversation on
failure. Use the attachment validator and configured limits for error text.

Key tab-scoped drafts by user, agent and conversation. Use "new" until
admission, then the thread ID. Restore text and skill once the skill list loads.
Make missing skills editable. Clear on admission via onSent. Attachments,
sidecar quotes, voice state and polish undo stay transient.

Auth UI note: the login page's "keep me signed in" option submits only `remember_me` to the Gateway and may persist only the email address through `core/auth/remember-login.ts`. Passwords and tokens must never be stored in frontend storage; the `HttpOnly access_token` and readable `csrf_token` cookies remain Gateway-owned.

`/goal` and `/compact` are built-in composer commands, not skill activations. `src/components/workspace/input-box.tsx` intercepts `/goal`, `/goal clear`, and `/goal <condition>` before normal chat submission, calling Gateway `GET/PUT/DELETE /api/threads/{thread_id}/goal`. Setting `/goal <condition>` also submits the condition text as the next user task so the agent starts running immediately; status and clear do not start a run. Goal and compact requests are tied to the current `threadId` with an `AbortController`, so switching threads or unmounting the composer aborts in-flight requests and stale responses cannot update the new thread's composer state. The chat pages render `GoalStatus` above the composer from `AgentThreadState.goal`, with local optimistic state until an incremental goal update or final state reload arrives. `/compact` calls `POST /api/threads/{thread_id}/compact` to summarize older active context while leaving the full visible chat history intact; it is skipped on new/empty threads and blocked server-side while a run is in flight. Thread rename uses the same serialized state-write route; the rename dialog stays open and surfaces the server error when an active run returns 409.

Only ordinary new chats prewarm while the person types. `useThreadChat` mints
the thread ID on new-page entry; `usePrewarmWorkspace` posts once to
`POST /api/threads/{id}/workspace/prewarm`. `prewarmThreadWorkspace` never rejects:
the first turn builds the sandbox if prewarm failed. Existing/mock chats and
conversations with a synth never prewarm.

`selectAgentInstances` fails closed. `readRefusal` alone decodes run/HTTP refusals;
remember a stream’s thread refusal before the SDK sees it. Unknown canonical
`agent_instance` bindings keep file/legacy controls inert. Everyone in a synth's
conversation opens its files and may attach input. Render a card
for every tool message carrying a validated human-input request. Disabled
controls retain their localized explanation. Only the latest network card in the current turn is actionable.

The `/` skill list stays reachable after a skill is selected: typing `/` in the editable text beside the chip reopens it, and picking an entry swaps the chip rather than adding a second one, because the wire format carries exactly one leading `/skill`. That list offers skills only while a chip is selected — a builtin command owns the whole composer line, so `/goal` behind a selected skill would submit as chat text instead of running the command. The trigger itself is unchanged: a slash only opens the list at the start of the input (`getLeadingSlashSkillQuery`), pinned by `tests/e2e/chat.spec.ts`.

Before changing human-input cards, their validators, replies or submit wiring,
read [core/messages/AGENTS.md](core/messages/AGENTS.md).

Tool-calling AI messages can contain visible text, such as an error explanation. `core/messages/utils.ts` keeps these turns in an `assistant:processing` group, and `components/workspace/messages/message-group.tsx` must render the text as a step. Read `tool_calls` through `core/messages/tool-calls.ts`: saved lists and arguments can be JSON text, and a decoded call (`isDecodedToolCall`) is never evidence of its outcome.
While the current turn is still loading, a content-only AI message after the latest visible human input also stays in that processing group until the turn settles: a provider may append tool-call chunks to the same message later, and classifying it as a final assistant bubble too early makes the text jump into the steps panel. `MessageGroup` therefore renders processing text even before the first tool call arrives.
The same rule applies after an earlier tool call: a later content-only AI message remains visible after the current last tool-call step while streaming, because that message may itself gain another tool call before the turn settles.
Because the same message is rendered by two different components over its lifetime, reasoning must sit above the answer text in both. Both draw `ReasoningDisclosure`: closed until the reader opens it, remembered per message by `OpenReasoningProvider`, so what was opened, its place and its focus survive the change. `MessageListItem` paints the settled bubble's disclosure above its content, so `MessageGroup` puts the trailing reasoning disclosure above the assistant text that follows it and `convertToSteps` emits a message's reasoning step before its content step — otherwise the two swap places the instant the turn settles (#4576). Assistant text emitted _before_ that reasoning keeps its earlier position; only the answer the reasoning produced moves below it.

Only `model_length_termination.detector == "stream_truncated_tool_call"` settles interrupted tool streams early. Show the partial answer with a separate localized notice. Copy puts the notice before Markdown, including open fences.

A conversation's Markdown or JSON export is the Gateway's (`GET /api/threads/{id}/export`, `core/threads/export.ts`), not the page's, so every transcript comes from one formatter. It reads the conversation's message feed, as `useThreadHistory` does, not the checkpoint, which summarization shortens. What it keeps is what this page draws: `contracts/visible_transcript_contract.json` holds `isHiddenFromUIMessage` and `extractContentFromMessage` to the Gateway's rules (`tests/unit/core/messages/visible-transcript-contract.test.ts`), and the Gateway also strips the `INTERNAL_MARKER_TAGS` blocks; change a display rule and the Gateway's together. A static demo has no Gateway, so it offers neither this nor _Download all my data_ (`core/account-export/`).

Edit-and-rerun is deliberately latest-turn-only. `core/messages/utils.ts::getLatestEditableTurn()` exposes a human turn only when the transcript is idle and the most recent visible turn ends in a terminal assistant message. `core/threads/hooks.ts::editAndRegenerateMessage()` calls `POST /api/threads/{id}/runs/edit-regenerate/prepare`, submits the returned replacement message/checkpoint/metadata through the same LangGraph stream path as regenerate, optimistically hides the superseded message ids, and clears the optimistic replacement once the persisted replacement arrives.

`MessageGroup` builds its tool-result and browser-preview lookups once per processing group before converting messages to steps. The lookup preserves the first non-empty result and first screenshot-bearing browser view for each tool-call ID, matching the streamed-message display semantics without repeatedly scanning the full group for every tool call.

### Key Patterns

- **Server Components by default**, `"use client"` only for interactive components
- **Static root boundary** — `src/app/layout.tsx` must not read cookies or import
  chat-only KaTeX/Streamdown styles. Auth, workspace and artifact-viewer layouts own the
  cookie-derived locale provider and read the product name (`core/product/server.ts`)
  for it. Server routes load one dictionary at a time through
  `core/i18n/translations.ts`; the client provider builds the formatter-bearing
  dictionaries from the name because functions cannot cross the RSC boundary.
  Scan all Streamdown chunks for token colors. Detect spacing from source. `/` is a
  static redirect to the workspace; keep rich-content CSS on the routes that render it.
- **Thread hooks** (`useThreadStream`, `useSubmitThread`, `useThreads`) are the primary API interface
- **Thread routes** — construct Web UI chat paths through `core/threads/utils.ts::pathOfThread()`, which percent-encodes both custom agent names and thread IDs before inserting them into route segments
- **LangGraph client** is a singleton obtained via `getAPIClient()` in `core/api/`
- **Run streams** (`core/api/stream-mode.ts`) allow only `values`, `messages-tuple`, `updates`, `debug`, `tasks`, `checkpoints` and `custom`. Reject other modes before HTTP without filtering or defaulting. Strip SDK `streamResumable`. SSE replay uses `Last-Event-ID`. Chat starts and rejoins force incremental `messages-tuple`, `updates` and `custom`, retaining requested extras like `debug` while preventing lazy SDK snapshots. Inspection outside chat and reloads after a replay gap support `values`. File-tool batching needs `messages-tuple`; avoid per-token SSE for `write_file` / `str_replace`. `core/threads/stream-state.ts` applies DeerFlow reducers to visible non-message updates and ignores irrelevant frames before SDK mutation. Only the SDK assembles and deduplicates chunks. Join captions and withdrawals by message ID. Keep `model_line` through history merges and localize shared captions and failures. Resend via `sendMessage` with prepared input and `resend_of`, preserving the draft.
- **SSE replay gaps** are handled in `core/api/api-client.ts`, which wraps both initial and joined run streams because the upstream SDK ignores unknown event names. An id-less backend `gap` control frame clears stale reconnect metadata, emits an internal `stream_replay_gap` custom event, reloads durable thread values, and resumes after the server-provided retained tail when one exists (or rejoins without a cursor if the buffer is empty), with up to five recovery rejoins after the original stream (six total stream calls on an all-gap exhaustion path). The wrapper remains a lazy async iterable because the SDK consumes it with `for await`. `core/threads/hooks.ts` clears optimistic/transient/subtask state, invalidates durable history caches, and shows the localized recovery warning; never let a gap fall through as a normal stream finish or cancel the still-running backend run.
- **What the run is doing** (`core/turn-progress/`) — the worker publishes advisory `custom` `turn_progress` frames (`run_id`, `stage` ∈ `preparing` | `workspace_starting` | `thinking`, `at_ms`) as each phase begins, the first at admission before any model token, each at most once per run and in order; `parseTurnProgress` refuses anything partial or with a stage it cannot name. `TurnProgressProvider` (mounted with the other chat providers) keeps the latest frame per thread — the chat and the sidecar stream different threads under the same providers — and the stream hook records under the thread it is streaming and clears that thread's slot on finish, error, stop and replay gap. `runActivityLabel` turns it into the activity row's label: the stage's translation (`runProgress.*`) until the turn has shown a tool card or answer text, then `runDuration.working` beside the clock. In conversations with reply details, the waiting line instead reuses the running step heading, with a separate timer outside the live region.
- Whole same-origin chat links become removable references after a fresh permitted thread lookup. `conversation_references` belongs in the SDK run context only for the submitting ordinary turn. Scope chips to the account, destination and grants, and retire them on admission. A tool import confirmation reads only the validated `imported_files` field on the import tool result. Its destination is an upload, separate from presented outputs and archives.
- **Presented files** — `hasPresentFiles` and `extractPresentFilesFromMessage` read the `present_files` call or `additional_kwargs.presented_files`; pass the group's messages: a decoded call counts only by its result's tag. The call owns its result's chips. A producing tool with a `present` argument keeps its step and opens a file group. These groups render prose only for AI messages. A tagged final answer keeps one assistant row with its chips, archive action, message ID and turn actions.
- **Delivery notices** (`core/artifact-delivery/`, `components/workspace/delivery/`) — runs that produce outputs without presenting a matching file fail the delivery fence. The worker publishes a `custom` `artifact_delivery_incomplete` frame with `run_id`, `message`, up to 20 `undelivered_paths`, and exact `undelivered_count`. Never use an `error` frame for this verdict: the SDK would abandon valid output and skip canonical-history settlement. The provider keys notices by run; render beside workspace changes under that run's answer, without a duplicate toast. `parseArtifactDeliveryFailure` and `parseArtifactDeliveryRecord` share strict validation. Explicit `scan_complete: false` with empty paths/count 0 instead renders a verification-failure notice, without claiming files are missing. `useRunArtifactDelivery` reads `GET .../runs/{run_id}/delivery` when no live verdict exists, gated on runId so static demos stay inert. Live and durable records must render identically. Transport failures reject, never become a cached empty verdict; terminal answers cache for five minutes. The separate `artifact_delivery_unverified` event means receipt persistence failed after presentation; it raises a session-only red toast. Archive download stays disabled in delivery notices because archives use the receipt's authoritative presented paths.
- **Streaming Markdown rendering** is owned by `core/streamdown`: Streamdown's `animated` / `isAnimating` API handles incremental word animation, while the shared `streamdownRenderingPlugins` config registers the named code-highlighting and Mermaid plugins required by Streamdown 2.5. Keep wrappers and derived configs wired to that shared object; do not reintroduce a rehype plugin that wraps every word, because reparsing a growing block remounts old words and replays their animation.
- Citation links in message and artifact Markdown must derive their `citation:` label from the full `ReactNode` children tree, since Streamdown may provide element or array children during streaming rather than a plain string.
- **Environment validation** uses `@t3-oss/env-nextjs` with Zod schemas (`src/env.js`). Skip with `SKIP_ENV_VALIDATION=1`
- **Subtask step history and runtime metadata** (`core/tasks/`, #3779). A provider can reuse a call ID. Dedupe results by journal message ID, key card state by dispatch message and call, and live events and step requests by run and call. If `sharedSubtaskDispatches` finds the call twice in a run, show only the card's own messages. The title falls back from `description` to `prompt`, then a generic label.
  `lifecycle.ts` reads the model from `task_started` and cumulative usage from `task_running`. Each start resets the live record; then keep the highest token total. Terminal `subagent_model_name` and `subagent_token_usage` restore folded cards without event reads. `buildVisibleHistoryMessages` carries `run_id` so a historical card can call `fetchSubtaskSteps`. Page a task's `subagent.step` events with `after_seq` until a short page; return none after two `subagent.start` events.
  `messageToStep` and `eventsToSteps` normalize live and persisted steps. `useUpdateSubtask` reads `tasksRef` so a late backfill keeps sibling updates. Merge steps by `message_index`. `stepsForDisplay` keeps tool and nonblank assistant steps, except a trailing result.

### Synths

Before changing synth, assignment, synth-file or assignment-proposal code, here
or under `components/` and `app/`, read
[core/agent-instances/AGENTS.md](core/agent-instances/AGENTS.md).

Agent defaults can replace mode presets. A thread effort selection is explicit. The SDK sends session and live CSRF credentials only on same-origin requests.

### Interaction Ownership

- New chat keeps starter alignment and scroll when notices change.
- Scheduled-task notices use the floating toaster until the chat toaster registers after mounting.
- `src/app/workspace/chats/[thread_id]/page.tsx` owns composer busy-state wiring.
- `src/app/workspace/chats/[thread_id]/page.tsx` owns branch-from-turn submission and navigation; sidecar `MessageList` instances do not receive the branch action.
- `core/threads/thread-branch-tree.ts` projects only loaded, same-pin branch lineage into Recent chats. Missing, malformed, cross-pin, self, or cyclic parents stay top-level; unpinned groups follow their freshest descendant while pinned root order stays stable. `recent-chat-list.tsx` caps visual indentation without changing the recursive order.
- Sidebar deletion confirmation lives outside virtualized rows to retain
  pending results and retries. Confirm once, retain failures, and recheck the
  route before redirecting. Each deletion step checks the workspace lifetime;
  retirement prevents further requests and callbacks.
- `src/app/workspace/chats/[thread_id]/page.tsx` and `src/app/workspace/agents/[agent_name]/chats/[thread_id]/page.tsx` own edit-and-rerun submission wiring because the page must preserve normal/custom-agent run context; `MessageList` only detects the latest editable user turn and renders the inline editor.
- `src/app/workspace/chats/[thread_id]/page.tsx` gates the Workspace Browser trigger and browser right panel on `/api/features -> browser_control.enabled`; `src/app/workspace/agents/[agent_name]/chats/[thread_id]/page.tsx` applies the same capability gate and additionally requires the Custom Agent's tool groups to be unrestricted or include `browser`. Default/failed feature discovery hides the browser control so optional backend installs do not show a dead Live socket.
- `src/app/workspace/chats/[thread_id]/page.tsx` and `src/app/workspace/agents/[agent_name]/chats/[thread_id]/page.tsx` own active-goal display state for their composer overlays.
- Title search stands alone. Ready `message_search` enables paged snippets
  and cancelable read-only context by message ID/sequence. Scope reads to the
  caller. Copy marks use `/mine`; refresh after replies.
- The artifact provider keeps one same-URL entry for explicitly opened full-window
  files. Selection and outgoing links replace it. Back refocuses without scrolling.
  Close clears it before Back. Docking and session restore add no entry.
- [Scheduled tasks](../README.md#scheduled-tasks). Show a task's next time
  through `core/tasks/coming-time.ts`: a minute past it, it is treated as unknown.
- Files guards publication. Personal and Shared use advertised folder reads and
  bounded flat search. Scope reads by account and grant. Distinguish missing
  folders from missing routes. Shared conversations reuse the loaded list for
  title search and resolve names by publisher ID. Cards and panels share `useSaveToMyFiles`:
  cards use rendered paths; panels check whether the open file can be saved.
- `message-list.tsx` gates answered/latest/pending human-input cards. Pages only forward responses to `sendMessage`. For `service_question`, the route alone controls access and closure. Use `ServiceMarkdown` for inert HTML, image descriptions and visible link URLs.
- `src/components/workspace/browser-view/browser-view-panel.tsx` forwards each physical pointer click as one `click` input; do not also emit `down`/`up` for the same gesture because the remote Playwright click would run twice.
- `src/components/workspace/browser-view/use-browser-stream.ts` requests binary JPEG
  frames with `frame_format=binary`; status, URL, tabs, and navigation rejection
  messages remain JSON. `LatestBrowserFrameBuffer` keeps only the newest pending
  frame, publishes through `useSyncExternalStore` at most once per animation
  frame, and owns object-URL revocation. Keep the Gateway's legacy JSON/base64
  frame path for older clients.
- `src/core/threads/hooks.ts` owns pre-submit upload state and thread submission.
- `src/components/workspace/chats/chat-box.tsx` owns the desktop right-panel layout, and **all three** right panels (artifacts, sidecar, browser) share one `ResizablePanelGroup` — do not fork a non-resizable branch per panel kind, which is how the artifacts divider silently lost its drag handle (#4465). Open/close is `collapse()` / `resize()` on the side panel's imperative handle, not conditional rendering, so the width can animate. Three constraints hold that together: the size transition is applied from the group as `[&>[data-panel]]:transition-[flex-grow]` because the sized flex item is the library's own `[data-panel]` element rather than the child `className` lands on; it is applied only while an open/close is in flight, so a drag is not interpolated frame by frame; and during the animation the panel content is held at its final width in `cqw` and clipped, because a reflowing message list re-runs its scroll-to-bottom (pinned by `tests/e2e/sidecar-chat.spec.ts`'s no-animated-scroll test) and a re-wrapping composer changes which responsive labels it shows. Because the panel is `collapsible`, the library can also collapse it to `0%` on its own when a drag crosses `minSize`, without going through the state that owns it. `onResize` records the last positive size while the pointer moves, but the owning `sidecar` / `browserView` / `artifactsOpen` state must only mirror a final `0%` layout from `onLayoutChanged`, after pointer release; closing on the first `0%` resize frame breaks a continuous drag that reaches the edge and then reverses before release.

On `model_stream_interrupted`, show `subagent_result_brief` once with
the error even when failure or timeout left no final step. On expansion
keep the button and warning in view before the prompt and steps.

Subtask history fills missing step indices; complete live steps win over delayed
bounded previews. Active-run timers use the server start with a local loading-edge
fallback. Batch followup receipts invalidate existing thread/history/input queries;
rendering or refresh never launches work. Confirmed background cancellation first
aborts exact list and task-detail reads without interrupting siblings.
Artifact quotations carry selected file and line provenance. Rewrites require an
exact canonical range and a writable personal output. Review updates only the
matching local draft; Save compares the captured SHA with the server version.
