### Data Flow

Chat stream HTTP 5xx failures show localized retry guidance with the status code.
Retain current agent/storage refusal handling and captured draft restoration;
never log arbitrary server response bodies for this presentation. Generic send
failures are reported once by the still-owned admission catch or SDK callback;
retain pending-attempt/view fences and the upload path's existing notice owner.

These contracts belong to Hartmesh's `frontend-hm/src/`. Keep API/stream
clients and application assets in this app; the upstream `frontend/` snapshot
is not a dependency. Existing shared fixtures under `contracts/` remain the
cross-language contract.

`selectStorageState` fails closed on missing/malformed/current failed discovery.
`selectTelegram` does too: a Telegram control that cannot work stays shown with its
sentence, and a bot token is never kept in state after its request.
File refusals map a nested 503 `reason` before its `message`; HTTP 507 uses the
root refusal envelope. Keep localized readiness/support and account retirement;
no customer-facing storage notice exposes byte capacities or pool terminology.

1. Optional composer helpers such as `core/input-polish` can rewrite the local draft before submission, and `core/voice-input` can transcribe browser microphone input into that same local draft; confirmed user input then flows to thread hooks (`core/threads/hooks.ts`) → LangGraph SDK streaming
2. Stream events update thread state (messages, artifacts, todos, goal). The main thread stream uses the LangGraph SDK's `throttle: true` mode so updates received in the same macrotask coalesce before React is notified; do not replace it with a numeric delay without validating the SDK's trailing-debounce behavior on a continuous stream.
   File-tool artifact auto-open work must run in an effect with timer cleanup; never schedule timers while rendering streamed `write_file` or `str_replace` updates.
   `ThreadState.artifacts` remains the authoritative artifact list. The artifacts provider persists panel UI state (`open`, selected path, and a refresh bootstrap cache) in session storage scoped by user and thread; legacy entries without an owner are ignored. An initial empty stream value must not overwrite restored state before history finishes loading.
   `core/threads/stream-state.ts` names the four keys this app renders from thread state — `title`, `artifacts`, `todos`, `goal` — and a client that merely _opens_ a conversation never sees a `values` frame carrying them. Its one state read is `POST .../history` (`fetchStateHistory: {limit: 1}`), whose `values` is a narrow projection, so a key missing there is blank on every fresh session — session storage hides it on a same-tab reload, not in a new tab or on another device. All four were missing until the history contract carried them: the artifact panel opened empty, inline relative images in assistant messages broke, the business-report card said "No file to download yet" under a report whose PDF, Word and Excel were in the thread and downloading fine, the todo list vanished, and — worst of the four — an active goal was invisible while it went on driving hidden continuation turns, so the chat answered the next message under a standing instruction with nothing on screen saying so. `goal` and `todos` are emitted only when set: a literal `goal: null` reads to `useActiveGoal` as an answer from the server and clears a local override. Do not read a new key from `thread.values` without adding it to that projection — `tests/unit/core/threads/history-contract.test.ts` fails if you do, because the mocked e2e writes its own history body and would otherwise pass either way.
   Formal artifact content is refreshed once when the run finishes; transient `write-file:` previews remain message-driven.
   The detail view exposes explicit editing only for an already-opened formal UTF-8 text artifact under `/mnt/user-data/outputs`. Drafts stay in provider memory until Save so switching right-side panels cannot discard them, render in Markdown/HTML preview, and are protected from remote refreshes by the loaded SHA-256 revision. Saving is disabled during an active run; a changed revision preserves the draft and surfaces a conflict instead of overwriting agent output.
   Regular artifact text loads request at most the first 1 MiB through an HTTP
   byte range. A truncated preview must stay lightweight and expose an explicit
   full-file action; do not mount CodeMirror for that artifact until the user
   requests and receives the complete content. The Gateway retains range
   ownership and returns 206/416 through `FileResponse`.
3. `useThreadHistory` loads persisted conversation pages from `GET /api/threads/{id}/messages/page`, preserving the backend's thread-global event `seq`; rendering overlays checkpoint/live copies at their matching canonical identities (a summarized checkpoint may contain a protected early input plus a recent tail). Context-compaction rescue diffs every retained visible identity rather than slicing at the first anchor, and keeps a run-scoped ledger of committed visible messages so replacement updates and repeated rolling checkpoint windows cannot erase an already displayed step. A checkpoint/transient prefix whose canonical position is still behind an unloaded cursor page is woven in before the first shared anchor, not discarded: both the checkpoint and seq-sorted history place it earlier, so that position is known even when the pages between are not. It must never be appended to the tail (#4065) — the tail is provably wrong — but suppressing it entirely is how a user's own question vanished from a long thread once the first 50-row history page no longer reached back to it (#4666). A collapsed unloaded gap is recoverable by paging; a dropped message is not. Weaving alone restores the message but not its exact position — after compaction the live window carries too few anchors — so both sides now carry the backend's thread-global `additional_kwargs.deerflow_seq`: `buildVisibleHistoryMessages` copies each row's `seq`, and the Gateway stamps it onto `values` frame messages it has already persisted. A live message whose seq is below the loaded window's lower bound is placed ahead of everything on screen instead of before the nearest anchor, which is what puts a compaction-rescued first user turn back at the head rather than mid-transcript. That split happens _before_ the anchor walk, not inside it: a compacted checkpoint can share no identity at all with the loaded page — it keeps only the current run's recent tail, while the page on screen was fetched turns earlier — and the anchor walk then never runs at all, which is precisely when a rescued turn most needs its seq. Doing the split inside the walk left that case appending the message after the whole window (#4666), the one arrangement #4065 proved wrong. A message without a seq (still streaming, so not in the feed yet) keeps the weaving path — the tail is already its correct position. Optimistic messages are then added without timestamp re-sorting. History invalidation preserves already-loaded pages so their established ordering positions are not discarded. Dynamic context re-keys the submitted user message from `X` to `X__user`; UI identity matching normalizes that reserved suffix only for human messages so the submitted frame and checkpoint replacement remain one visible turn. A locally submitted turn also records its pre-submit identity baseline: if `messages-tuple` publishes new AI/tool steps before canonical history (or replay-gap recovery) publishes that turn's human message, render ordering moves only those non-baseline visible steps behind the new human while leaving history, hidden controls, and reconnected runs untouched. Keep that local order anchor through finish, stop, and stream error because the SDK's settled frame can retain transient event order; replace it on the next local submit and clear it on thread switch or replay-gap recovery.
4. Stop awaits reconnect-run cancellation (`wait=1`) then SDK stop. Keep the composer busy until drain. On failure keep the stream, show the error and refetch once. Account-key Queue/Steer. Retain uncertain request IDs until 409. Join only runs from responses fetched after opening the view and save the reconnect pointer. See the [queued file contract](../../backend/docs/API.md#submit-an-input-while-a-web-run-is-active).
5. TanStack Query manages server state; localStorage stores user settings. The
   QueryClient belongs to its mounted provider, never a module singleton.
   AuthProvider remounts its descendants when the user or effective permissions
   change, disposing queries and isolating late callbacks from the new client.
   Logout unmounts private UI before clearing the cookie; auth refreshes cannot
   restore an identity superseded by logout or another completed probe.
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
   Feature discovery uses one `["features"]` query per QueryClient. Branding,
   browser, MCP tasks, subagent batches, workspace presentation and Agents API
   hooks select from its raw response and share two retries; mount/focus still
   refresh stale data. Keep their own unknown/error defaults: branding waits,
   optional capabilities stay disabled, developer screens stay available, and
   Agents API keeps its last-known fallback. Do not split the transport cache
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
   mutation, disables switches until that mutation's success refetch completes,
   displays the backend error `detail` through a toast, and invalidates
   `["mcpConfig"]` only after success.
   Server management uses targeted `POST /api/mcp/config/servers`,
   `PUT /api/mcp/config/server`, and bodyless
   `DELETE /api/mcp/config/servers/{server_name}` mutations. Delete names are
   percent-encoded, including legacy empty and slash-containing names; every
   successful mutation invalidates the account/role-scoped `["mcpConfig", …]` after the response.
   The remote form edits the complete masked definition. Preserve existing header
   spelling and the exact mask. Check only a saved name and render fixed result codes.
   Agent connection queries are account-, permission- and generation-scoped.
   Viewer rows have only name and host. Confirm a grant against the current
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
   Settings > Integrations uses a local generation only to suppress stale React
   callbacks; server-issued Lark flow generations must be passed through every
   config/auth completion and across switch-or-register to authorization chains
   so backend cross-tab ordering remains authoritative.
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

The workspace-change card follows the same rule: it is resolved from `(threadId, runId)` alone, so every AI message of a run would render an identical copy. A run ends in more than one terminal assistant bubble whenever the model emits answer text that never gains a tool call, so `core/messages/workspace-change-anchor.ts` picks the run's last assistant bubble and `MessageListItem` renders the badge only for that anchor (#4555). Any future run-scoped display belongs in the same place — do not hang one off every message. The two anchor helpers deliberately differ in which group types they accept as a run's last position, because an anchor is only useful where the display is actually rendered: run duration is emitted by `MessageList` around every group, so it accepts any type, while the workspace-change card comes from `MessageListItem` and so restricts to `assistant`. Keep a new helper's candidate set matched to its own render site rather than unifying them.

The main message box shows pre-admission failures in its status region.
The stream hook maps the failure before the generic toast path and scopes it
to the current route. Retain the draft until admission and send only through
the same form on retry. Attachment limits use the existing validator and the
configured limits in the visible explanation.

Composer drafts are tab-scoped browser state. `core/threads/composer-draft.ts` stores only text plus the selected slash-skill name in `sessionStorage`, keyed by user, agent, and logical conversation scope. New-chat pages pass the stable scope `"new"` because their runtime `threadId` is a fresh UUID on every reload; established conversations use their real thread ID. `InputBox` waits for enabled skills before restoring a skill chip, degrades a missing/disabled skill back to editable slash text, and clears the stored draft through `SendMessageOptions.onSent` only after the send passes the in-flight guard. Attachments, sidecar quotes, voice state, and polish undo state are not persisted.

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

Chat history stores structured human input requests in `ToolMessage.artifact.human_input`, `src/core/messages/human-input.ts` owns the runtime validators/types, and `src/components/workspace/messages/human-input-card.tsx` renders the reusable card. The protocol is versioned on the request side only: v1 covers `free_text` / `choice_with_other`, and v2 adds `form` (typed fields — text/textarea/number/select/multi_select/checkbox/date — with required-field validation in the card). Replies deliberately stay on the v1 response protocol: the form card submits a `response_kind: "text"` reply whose value is the human-readable summary plus one JSON block keyed by stable field names (`buildHumanInputFormSubmissionValue` — the readable part alone is ambiguous because labels/values may contain the separators), so the model can reconstruct the submitted mapping without a structured response kind. The validators reject unknown versions/modes (and field names colliding with JS `Object.prototype` members) so future protocol bumps degrade to the plain-text ToolMessage fallback rather than rendering a broken card. Form values are read through own-property access only (`readHumanInputFormValue`); select fields stay controlled from their empty-string placeholder state through selection; checkbox fields are native `<input type="checkbox">` controls seeded to an explicit `false` (`buildInitialHumanInputFormValues`) so an untouched checkbox submits as "no" while a `required` checkbox keeps must-agree semantics (no HTML `required` attribute — native constraint validation would intercept the custom submit path), and form controls carry label/`htmlFor`, `aria-required` plus a visually-hidden localized "required" marker, and `aria-invalid`/error associations whose error node stays mounted while any field is still invalid. Composer-bypass closure: `deriveHumanInputThreadState` treats a visible plain human message as answering the latest unanswered request opened before it (only the latest — nothing guarantees a single outstanding request across runs, and closing all would silently swallow older decisions; an older request left open simply becomes the active card again). This lets current users bypass a structured form through the normal composer and preserves compatibility with old v1-only frontends that degrade a v2 request to plain text. `MessageList` owns answered/latest/pending state for visible cards, but derives answered responses from raw `thread.messages` because replies are hidden; pending cards clear when the hidden reply appears, when dispatch is dropped, or when a new `thread.error` reports an async stream failure. Page-level card submit callbacks must send a normal human message and put `hide_from_ui: true` plus the response payload in the fourth `sendMessage(..., options)` argument as `options.additionalKwargs`; the third argument remains run context such as `{ agent_name }`. Composer entry points remain enabled while a human-input request is open; a normal visible message intentionally bypasses the card and starts the next run without structured response metadata.

Tool-calling AI messages can contain user-visible text as well as `tool_calls`. `core/messages/utils.ts` keeps these turns in an `assistant:processing` group, and `components/workspace/messages/message-group.tsx` must render the visible text as a processing step instead of treating the message as only tool metadata. This preserves provider text such as error explanations or "trying another approach" notes during tool-heavy runs.
While the current turn is still loading, a content-only AI message after the latest visible human input also stays in that processing group until the turn settles: a provider may append tool-call chunks to the same message later, and classifying it as a final assistant bubble too early makes the text jump into the steps panel. `MessageGroup` therefore renders processing text even before the first tool call arrives.
The same rule applies after an earlier tool call: a later content-only AI message remains visible after the current last tool-call step while streaming, because that message may itself gain another tool call before the turn settles.
Because the same message is rendered by two different components over its lifetime, reasoning must sit above the answer text in both. `MessageListItem` paints the settled bubble's `<Reasoning>` disclosure above its content, so `MessageGroup` puts the trailing reasoning disclosure above the assistant text that follows it and `convertToSteps` emits a message's reasoning step before its content step — otherwise the two swap places the instant the turn settles (#4576). Assistant text emitted _before_ that reasoning keeps its earlier position; only the answer the reasoning produced moves below it.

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
  dictionaries from the name because functions cannot cross the RSC boundary. `/` is a
  static redirect to the workspace; keep rich-content CSS on the routes that render it.
- **Thread hooks** (`useThreadStream`, `useSubmitThread`, `useThreads`) are the primary API interface
- **Thread routes** — construct Web UI chat paths through `core/threads/utils.ts::pathOfThread()`, which percent-encodes both custom agent names and thread IDs before inserting them into route segments
- **LangGraph client** is a singleton obtained via `getAPIClient()` in `core/api/`
- **Run stream options** are sanitized by `core/api/stream-mode.ts`: the Gateway-supported set is `values`, `messages-tuple`, `updates`, `debug`, `tasks`, `checkpoints`, and `custom`; any request containing an unsupported mode throws before HTTP instead of being partially forwarded or silently defaulting to `values`. `streamResumable` is retained by thread hooks only for SDK-side reconnect bookkeeping but stripped before the HTTP request because the Gateway does not accept that request option; actual replay uses the SSE `Last-Event-ID` cursor. The main chat client's initial and rejoined streams are forced to incremental `messages-tuple`, `updates`, and `custom` modes so SDK lazy tracking cannot add repeated full-state `values` snapshots; explicitly requested non-snapshot modes such as `debug`, `tasks`, and `checkpoints` are preserved. `values` remains supported outside this chat wrapper for explicit state inspection and by the replay-gap durable-state reload below. The backend file-tool chunk batcher is keyed to `messages-tuple`, not `values`, so omitting snapshots must not regress `write_file` / `str_replace` streaming into one SSE frame per model token. `core/threads/stream-state.ts` folds the user-visible non-message fields from `updates` with the matching DeerFlow reducer semantics and rejects irrelevant frames before calling the SDK mutator, while the SDK's `messages-tuple` manager remains the sole owner of live message chunk assembly and deduplication. Keep this boundary aligned with the backend request schema; `messages` and `events` are not supported and must not be forwarded.
- **SSE replay gaps** are handled in `core/api/api-client.ts`, which wraps both initial and joined run streams because the upstream SDK ignores unknown event names. An id-less backend `gap` control frame clears stale reconnect metadata, emits an internal `stream_replay_gap` custom event, reloads durable thread values, and resumes after the server-provided retained tail when one exists (or rejoins without a cursor if the buffer is empty), with up to five recovery rejoins after the original stream (six total stream calls on an all-gap exhaustion path). The wrapper remains a lazy async iterable because the SDK consumes it with `for await`. `core/threads/hooks.ts` clears optimistic/transient/subtask state, invalidates durable history caches, and shows the localized recovery warning; never let a gap fall through as a normal stream finish or cancel the still-running backend run.
- **What the run is doing** (`core/turn-progress/`) — the worker publishes advisory `custom` `turn_progress` frames (`run_id`, `stage` ∈ `preparing` | `workspace_starting` | `thinking`, `at_ms`) as each phase begins, the first at admission before any model token, each at most once per run and in order; `parseTurnProgress` refuses anything partial or with a stage it cannot name. `TurnProgressProvider` (mounted with the other chat providers) keeps the latest frame per thread — the chat and the sidecar stream different threads under the same providers — and the stream hook records under the thread it is streaming and clears that thread's slot on finish, error, stop and replay gap. `runActivityLabel` turns it into the activity row's label: the stage's translation (`runProgress.*`) until the turn has shown a tool card or answer text, then `runDuration.working` beside the clock, since the card or the prose already says what is happening. So the first honest word appears within the run's first moments rather than at its first tool card.
- Whole same-origin chat links become removable references after a fresh permitted thread lookup. `conversation_references` belongs in the SDK run context only for the submitting ordinary turn. Scope chips to the account, destination and grants, and retire them on admission. A tool import confirmation reads only the validated `imported_files` field on the import tool result. Its destination is an upload, separate from presented outputs and archives.
- **Presented files** — `hasPresentFiles` and `extractPresentFilesFromMessage` read the `present_files` call or `additional_kwargs.presented_files`. The call owns its result's chips. A producing tool with a `present` argument keeps its step and opens a file group. These groups render prose only for AI messages. A tagged final answer keeps one ordinary assistant row with its chips, archive action, message ID and turn actions.
- **Delivery notices** (`core/artifact-delivery/`, `components/workspace/delivery/`) — runs that produce outputs without presenting a matching file fail the delivery fence. The worker publishes a `custom` `artifact_delivery_incomplete` frame with `run_id`, `message`, up to 20 `undelivered_paths`, and exact `undelivered_count`. Never use an `error` frame for this verdict: the SDK would abandon valid output and skip canonical-history settlement. The provider keys notices by run; render beside workspace changes under that run's answer, without a duplicate toast. `parseArtifactDeliveryFailure` and `parseArtifactDeliveryRecord` share strict validation. Explicit `scan_complete: false` with empty paths/count 0 instead renders a verification-failure notice, without claiming files are missing. `useRunArtifactDelivery` reads `GET .../runs/{run_id}/delivery` when no live verdict exists, gated on runId so static demos stay inert. Live and durable records must render identically. Transport failures reject, never become a cached empty verdict; terminal answers cache for five minutes. The separate `artifact_delivery_unverified` event means receipt persistence failed after presentation; it raises a session-only red toast. Archive download stays disabled in delivery notices because archives use the receipt's authoritative presented paths.
- **Streaming Markdown rendering** is owned by `core/streamdown`: Streamdown's `animated` / `isAnimating` API handles incremental word animation, while the shared `streamdownRenderingPlugins` config registers the named code-highlighting and Mermaid plugins required by Streamdown 2.5. Keep wrappers and derived configs wired to that shared object; do not reintroduce a rehype plugin that wraps every word, because reparsing a growing block remounts old words and replays their animation.
- Citation links in message and artifact Markdown must derive their `citation:` label from the full `ReactNode` children tree, since Streamdown may provide element or array children during streaming rather than a plain string.
- **Environment validation** uses `@t3-oss/env-nextjs` with Zod schemas (`src/env.js`). Skip with `SKIP_ENV_VALIDATION=1`
- **Subtask step history and runtime metadata** (`core/tasks/`) — the subtask card shows a subagent's full step timeline (#3779): its assistant reasoning turns interleaved with the tools it ran. The task tool's model-visible `description` is an optional progress label; `MessageList` uses the required `prompt` (then the localized generic subtask label) when a provider omits it, so a valid task call never renders a blank card title. `Subtask.steps[]` is accumulated live from `task_running` events (appended via `mergeSteps`, not overwritten) and backfilled on expand for historical runs by `fetchSubtaskSteps`, which pages the events endpoint scoped to one task (GET `/runs/{runId}/events?event_types=subagent.step&task_id=…&after_seq=…`) until a short page, so the run-wide limit can't truncate the timeline. `task_started` carries the effective `model_name`; `task_running` carries a cumulative usage snapshot after each completed LLM call. `core/tasks/lifecycle.ts` normalizes these additive events, and `computeNextSubtask` keeps the largest cumulative total so replayed or late SSE frames cannot double-count or roll the folded card backward. Terminal ToolMessage metadata (`subagent_model_name` / `subagent_token_usage`) restores the same values from normal history after reload; no per-card event fetch is needed. `core/tasks/steps.ts` is the pure step model: `messageToStep` (live), `eventsToSteps` (reload), `mergeSteps` (dedup by `message_index`), and `stepsForDisplay` (what the card renders — keeps tool steps + AI steps with text, drops the trailing final-answer AI step when completed since it's shown as `result`). `core/tasks/context.tsx`'s `useUpdateSubtask` applies updates against a `tasksRef` mirroring the latest state (not a closure snapshot), so a late-resolving `fetchSubtaskSteps` backfill merges into current state instead of clobbering SSE steps or sibling subtasks that arrived meanwhile. The owning `run_id` is carried onto history content messages in `buildVisibleHistoryMessages` so the card can resolve the events endpoint.

### Synths

`core/agent-instances/synths.ts` holds the views and requests. Only `isOwner` decides what a
reader may change; only `sharing`, fixed at creation, decides between the private and the
shared form of a text, never `shared_count`; `owner_id === null` is a synth without an owner.
`useRefusalReader` and `refusals.ts` turn a refusal code into the sentence for that reader;
server prose is never shown. A code the table does not hold reads as the general error.
Mark notices as seen with the `loaded_at` of the list the page first showed, once per visit.
Only Settings' Memory section reads memory, and only for the owner.

The conversation routes answer who may read: a 404 from `GET …/participants` withdraws the
conversation. Senders come from the Gateway's stamp (`senderOf`), so nobody edits or repeats
another person's message. Branching, adding people and leaving follow the conversation's kind.
A line about an added person is placed by time and is no message.

Work controls separate delegation, explicit activation and review. Everyone with access
delegates, starts and resumes; the owner changes assignments, answers questions and reviews
exact statements; the requester or the owner stops an attempt. Sources are chosen from the
library, the assignments and Shared (`work-sources.tsx`). An attempt's conversation is a link
only while `conversation_readable` holds. Retain uncertain mutation bodies/IDs, retire actions on account/permission changes,
and capture revisions for drafts and acknowledgements. Source projections carry
read-only availability metadata: strip it from command DTOs and require explicit
consent before replacing unavailable references. Definition policy settings do not
change an existing synth until its owner saves the brief. Activation requires current
access plus run/agent ceilings and names no conversation. Preserve the activation
identity across unknown replies; receipt recovery never changes the bound thread.
Unresolved attempts prohibit replacement. Polling preserves captured draft/review
bases. Candidate reports are separate from submitted outcomes; a response starts no
run. Work Stop captures its attempt/revisions; guarded retries never stop a replacement.
Stopping/uncertain recovery stays collapsed under Advanced and requires exact
completed containment receipts and the owner. Work and Attention open a source through the
route of its place with its exact path. Questions and replies remain available during
execution holds and never start work.

`area-files.tsx` shows one conversation's, one assignment's or the earlier files;
`library-files.tsx` the library. Each shows only the unfinished changes of its own place.
`storage-busy` replaces the list, for the owner too. A save to the library of a shared synth
asks first; repeat an unanswered one with its operation.

Agent defaults can replace mode presets. A thread effort selection is explicit. The SDK sends session and live CSRF credentials only on same-origin requests.

### Interaction Ownership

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
- Chats searches titles independently. A ready `message_search` capability enables paged snippets and a separate, cancellable read-only context request for the selected message ID and sequence. Both are scoped to the current caller.
- `src/app/workspace/files/page.tsx` hosts Files and its guarded publication actions. Personal and Shared browsing requests the advertised direct folder. An active location search requests the bounded flat listing. Keep both reads scoped to the current account and grant, and distinguish a missing folder from a missing protocol route. Report cards and artifact panels share `core/files/hooks.ts::useSaveToMyFiles`. Cards supply their rendered paths; panels check whether the open file is keepable.
- `src/components/workspace/messages/message-list.tsx` owns human-input card answered/latest/pending gating; entry pages only translate a submitted card response into `sendMessage` calls.
- `src/components/workspace/browser-view/browser-view-panel.tsx` forwards each physical pointer click as one `click` input; do not also emit `down`/`up` for the same gesture because the remote Playwright click would run twice.
- `src/components/workspace/browser-view/use-browser-stream.ts` requests binary JPEG
  frames with `frame_format=binary`; status, URL, tabs, and navigation rejection
  messages remain JSON. `LatestBrowserFrameBuffer` keeps only the newest pending
  frame, publishes through `useSyncExternalStore` at most once per animation
  frame, and owns object-URL revocation. Keep the Gateway's legacy JSON/base64
  frame path for older clients.
- `src/core/threads/hooks.ts` owns pre-submit upload state and thread submission.
- `src/components/workspace/chats/chat-box.tsx` owns the desktop right-panel layout, and **all three** right panels (artifacts, sidecar, browser) share one `ResizablePanelGroup` — do not fork a non-resizable branch per panel kind, which is how the artifacts divider silently lost its drag handle (#4465). Open/close is `collapse()` / `resize()` on the side panel's imperative handle, not conditional rendering, so the width can animate. Three constraints hold that together: the size transition is applied from the group as `[&>[data-panel]]:transition-[flex-grow]` because the sized flex item is the library's own `[data-panel]` element rather than the child `className` lands on; it is applied only while an open/close is in flight, so a drag is not interpolated frame by frame; and during the animation the panel content is held at its final width in `cqw` and clipped, because a reflowing message list re-runs its scroll-to-bottom (pinned by `tests/e2e/sidecar-chat.spec.ts`'s no-animated-scroll test) and a re-wrapping composer changes which responsive labels it shows. Because the panel is `collapsible`, the library can also collapse it to `0%` on its own when a drag crosses `minSize`, without going through the state that owns it. `onResize` records the last positive size while the pointer moves, but the owning `sidecar` / `browserView` / `artifactsOpen` state must only mirror a final `0%` layout from `onLayoutChanged`, after pointer release; closing on the first `0%` resize frame breaks a continuous drag that reaches the edge and then reverses before release.

Subtask history fills missing step indices; complete live steps win over delayed
bounded previews. Active-run timers use the server start with a local loading-edge
fallback. Batch followup receipts invalidate existing thread/history/input queries;
rendering or refresh never launches work. Confirmed background cancellation first
aborts exact list and task-detail reads without interrupting siblings.
Artifact quotations carry selected file and line provenance. Rewrites require an
exact canonical range and a writable personal output. Review updates only the
matching local draft; Save compares the captured SHA with the server version.

Assignment proposal artifacts render as `assistant:assignment-card` groups only in
conversations with a synth. Validate version, tool identity and bounded draft
fields; keep the result among steps and the card terminal. In a web conversation the
card opens the assignment form with the draft; in a Telegram one its plain-text details
and the Assignments link offer no mutation or Telegram-draft state. Full adapter contract:
[Work guide](../../backend/docs/TELEGRAM_WORK.md).
