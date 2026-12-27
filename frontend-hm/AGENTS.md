# AGENTS.md

`CLAUDE.md` imports this guide. Build in `frontend-hm/`. Never import from
pinned `../frontend/`; port deliberately. HTTP, SSE, WebSocket and `../contracts/`
are the backend boundary. [Isolation](../docs/FRONTEND_ISOLATION.md) and
[synth workflows](README.md#synth-workflows).

Management UI uses `useCustomerAdministration()` from `/api/features`, keyed by
account ID and role, with missing flags denied. Private skill management requires
delegation. Delegated private owners receive the Skills section. Skill queries and clone
previews are keyed/fenced by account and role. Provided/Private tabs show server
origin; copies default to distinct names and same-name overrides require a
separate explicit choice. Archive override consent is account-local and never
implies replacing an existing private package. Account unmount or capability
retirement fences pending upload results/findings; the server still drains
admitted mutations. Settings includes shadowed public baselines and sends an
explicit mutation scope. Signed-in admins may switch bundled skills for the
deployment. Synthetic sessions show read-only status. Skill drafts can still be
created as artifacts. Local MCP controls require effective delegation, and remote
preferences retain their existing behavior. EN/ZH notices use configured provider links.

Use `control-target` for hit areas. Keep notices clickable in dialogs and sheets.
Native selection outlines follow keyboard input. Previews restore file-button focus.
Offline logout expires session cookies through a frontend POST.

## Project Overview

`/workspace/synths` lists synths under Mine and Shared with me; `/workspace/synths/company`
is the administrator's page. While Gateway reports `synth_start`, `/workspace/synths/new` begins
with a description (`own-words-box.tsx`, where Gateway's `own_words` allows it) or a job, and `/workspace/synths/copy` makes a shared copy of a private synth. New words or requests on a released screen wait behind `useSynthStart()`; `synth-start-closed.spec.ts` compares the closed screens with a recording. `/workspace/instances` owns a synth's four tabs; the former
addresses redirect. Apply current access and provider ceilings, account/role caches and
retired-action fences. Retry exact intents; 202 is pending.
Viewer-scoped `/api/search` is cancellable; demos filter locally. Synth previews use area URLs. Keep audited writes, hash checks and unique conflict copies.
Chat attachments are local copies. Account-scoped library uploads recheck access, incarnation and receipts across routes. Pickers send destination references, read synths on demand and copy My files by path. Confirm copies into a synth's conversation with the names of everyone in it; reconcile by ID and verify receipt, Home and execution.
Binding discovery hides ordinary artifacts and preserves selection. Confirmed bindings retire the panel. Browser, sidecar and scheduling are personal. Use instance memory APIs. Batch controls come from the Gateway. Startup notices stay outside history.
Synth chat reads storage capacity from the detail query. A full-storage refusal
requires a fresh capacity reading before Send reopens. See the [source guidance](src/AGENTS.md#synths).

`/workspace/spaces` uses account-scoped queries and host grants. Send captured
generation/SHA for edits and attachment IDs for retirement; preserve conflict
drafts. Abort account/component work and late navigation. ADMIN recovery needs
explicit restore/delete acceptance. Active content remains text/download only.

Existing extension pages negotiate resource API v1. Resolve `?space=<id>` under
current grants before mounting, pass immutable resource facts, and bind action
headers independently of payload. Abort retired reads/mounts/actions; backend
rechecks access. See [the contract](../docs/STORAGE_SPACES.md#extension-storage-contract).

`ArtifactFileControls` serves passive/native renderers through explicit exports,
collection suggestions, bounded live probes and existing storage/Undo lifetimes.
Legacy probes share the reader. `core/api/abort.ts` observes late work; retired
responses cancel unread bodies before rejection and cannot navigate on late 401.

`core/artifact-views/{associations,source-view}.ts` resolves one-hop relations
only among already-presented same-directory candidates. Never glob, expand or
prefetch history. Limits: eight candidates, two readers, 1 MiB/20 seconds per
view. Reject partial sets, malformed/unreadable data and ambiguous/weak revisions.
Cache only the active source under viewer/thread/path/candidate identity with
zero inactive retention. Ordinary/legacy readers stay available; only unique
valid views take preference. Completeness is view-specific. Preserve explicit
Code selection, canonical editing and copy.

`core/extensions/` reuses authenticated startup `/api/plugins` discovery/module
transports. Page-only browser API v1 remains supported; artifact v1 is additive
in `artifacts`, separate from `surfaces`. Never register artifacts as pages.
`PluginArtifactPresentation` mounts through the existing Shadow DOM lifecycle
or validates a passive return. Shadow DOM isolates styles, not privileges;
operator-installed modules are trusted and share no React runtime.

Select handlers by installed suffix; ambiguity uses ordinary access. Mount by
account/thread/path/module/source SHA-256/locale/theme. Cancellation retires
services, disposes controllers/raster URLs and prevents late toasts.
Bound discovery, module and transcript reads. `preview=namespace/id` keys
include viewer and byte budgets. A busy response offers Retry. On failure,
offer Download for binary files or bounded text for recognized text formats.
Permission/path failures remain terminal. See [plugin capability](../contracts/artifact_view/plugins.md).

`core/artifact-views/` owns `*.view.json` (v1/v2) and `ArtifactView`: six flat
primitives, authored strings and explicit local exports. Returned views group
under one card and keep their documents in working-file downloads. Decode UTF-8 fatally; bounded
stream reads handle ignored Range. Validate metadata/body completeness and keep
source/projection reads separate. Export only server-owned `presented_files`,
not incidental discovery or unanswered `present_files`. Live probes bind
thread/view/revision/exact paths, with four readers/ten-second deadlines and
unused-data disposal. Report foot actions reuse lifetime-aware save/share/Undo
with explicit paths and collection hints. Office previews keep their own actions.

Effect-owned `ArtifactImageSession` binds account/thread/path/revision, including
StrictMode replay. Validate complete PNG/JPEG framing before decode; bound bytes,
pixels and concurrency, own cancellation/URL revocation, and keep placeholders
on failure. See [contract/budgets](../contracts/artifact_view/README.md). No
business schema, calculation, interpreter or module registration belongs here.

Installed projections use canonical source SHA-256 revisions. Keep source and
projection queries separate; Code/edit/copy/download use canonical bytes. Bad
projections fall back to bounded source reads. Never save or reconcile drafts
from projection bytes. Full-file selection binds thread/path; completion refreshes
the active query.

Product scope: [frontend isolation guide](../docs/FRONTEND_ISOLATION.md#product-scope).

**Stack**: Next.js 16, React 19, TypeScript 5.8, Tailwind CSS 4, pnpm 10.26.2. Requires Node.js 22+ and pnpm 10.26.2+.

### Core dependencies

- **LangGraph SDK** (`@langchain/langgraph-sdk` ^1.5.3) — Agent orchestration and streaming
- **LangChain Core** (`@langchain/core` ^1.1.15) — Fundamental AI building blocks
- **TanStack Query** (`@tanstack/react-query` ^5.90.17) — Server state management
- **UI**: Shadcn UI, MagicUI, React Bits, and Vercel AI SDK elements (generated from registries — see Code Style)

## Commands

| Command          | Purpose                                       |
| ---------------- | --------------------------------------------- |
| `pnpm dev`       | Start the development server with Webpack     |
| `pnpm build`     | Production build                              |
| `pnpm check`     | Lint + type check (run before committing)     |
| `pnpm lint`      | ESLint only                                   |
| `pnpm lint:fix`  | ESLint with auto-fix                          |
| `pnpm format`    | Prettier check (`pnpm format:write` to apply) |
| `pnpm test`      | Run unit tests with Rstest                    |
| `pnpm test:e2e`  | Run E2E tests with Playwright (Chromium)      |
| `pnpm typecheck` | TypeScript type check (`tsc --noEmit`)        |
| `pnpm start`     | Start production server                       |

The production Docker image resolves the `packageManager`-pinned pnpm release
at build time into the shared `/opt/corepack` cache. Keep that cache readable by
the chart's non-root uid 1000 so `pnpm start` never downloads its toolchain.
Next builds type-check product sources with `tsconfig.build.json`; provider-dependent
test fixtures remain in the default `tsconfig.json` checked by `pnpm check`.
The frontend image must build without sibling backend source files.

Mirror `src/` in `tests/unit/`; use `@/` imports.

Webpack is the development default. Opt into Turbopack with `DEER_FLOW_DEV_BUNDLER=turbo`.

Rstest has node and happy-dom projects in `rstest.config.ts`. Pure logic uses
`*.test.ts(x)`; React hooks/components use `*.dom.test.ts(x)`. Keep effect,
cleanup and store-order tests under real React rather than mocking React.
Only DOM tests pay the document environment's higher runtime cost.
Their `findBy*` and `waitFor` return after pending passive effects have run
(`tests/unit/helpers/effects-have-run.ts`).
Content/state DOM suites may mock decorative `FlipDisplay` with
`tests/unit/helpers/flip-display.tsx` (keeps children, classes and keyed
remounts): Happy DOM 21 rejects a cancelled animation's `finished` promise.

Use task-specific disk-backed `TMPDIR`, `TMP` and `TEMP` for suites. Set
`HARTMESH_TEST_OUTPUT` to a directory there when using Rstest's
`--dev.writeToDisk`; its compiled bundles then stay outside this checkout.
Bound focused runs with `--pool.maxWorkers 2 --pool.minWorkers 1
--maxConcurrency 2`; keep total test workers at four or fewer.

For browser checks beside a running development server, set `NEXT_DIST_DIR` to
an ignored `.next-hartmesh-*` directory and `NEXT_TSCONFIG_PATH` to a task-owned
config under `.hartmesh-test/` extending `../tsconfig.build.json`. Next can update
that config without rewriting the tracked build config. Use the same variables
for build and start, distinct ports, and disk-backed suite temporary directories.

Use `data-theme-part` for shared appearance rules, with `.theme-message` and
`.theme-answer` on the prose renderers. Mark the outer card only. Keep local
radii as fallbacks. Keep paintTheme and validRecord standalone for first paint. Only signed-in sessions fetch theme records and fonts. [Compare screens](tests/appearance/README.md) on changes.

In `tests/e2e/`, mock APIs with `page.route()`. `pnpm test:e2e` runs desktop Chromium. Select `chromium-phone`, `webkit-phone` or `webkit-desktop` with `pnpm exec playwright test --project=…`. Both phones select `@phone` and `@workspace-smoke`; desktop WebKit selects smoke.

`playwright.real-backend.config.ts` runs an isolated replay Gateway without provider
credentials. `playwright.gateway-auth.config.ts` adds auth for login, SSR sessions,
CSRF and logout via the same-origin proxy.

Service cards retry status reads only. See `service-question-card.spec.ts`.

With backend test dependencies installed, `pnpm exec playwright test -c` runs:

- `playwright.company-keys.config.ts`: local model server and SQLite Gateway.
  Decode test results with `core/ai-models/ndjson.ts`.
- `playwright.service-connections.config.ts`: Gateways and local services (provided and registered clients, both key forms, and the
  provider's app with a company per test). Signed bundle dispatch repeats Sample
  Mail and Sample Pay on the candidate. Saved chats read the suggestion
  checkpoint and recheck tool eligibility after sign-in.
- `playwright.slack-app.config.ts`: the provider's Slack app.

`playwright.docker-acceptance.config.ts` exercises production images and real
application services with synthetic inference. Run it from the repository root
through `python3 scripts/docker_acceptance.py`; see [release validation](../RELEASING.md#docker-acceptance).

## Architecture

Channels keeps account reads independent. Directory errors mean unknown availability
and company counts, never withdrawal.

```
Frontend (Next.js) ──▶ LangGraph SDK ──▶ LangGraph Backend (lead_agent)
                                              ├── Sub-Agents
                                              └── Tools & Skills
```

The frontend is a stateful chat application. Users create **threads** (conversations), send messages, set thread-scoped `/goal` completion conditions, and receive streamed AI responses. The backend orchestrates agents that can produce **artifacts** (files/code), **todos**, and goal state updates.

### Source Layout (`src/`)

- **`app/`** — Next.js App Router. Routes include `/` (a redirect to the workspace, which sends someone signed out to sign-in), `/workspace/chats/[thread_id]` (authenticated chat), `/workspace/agents/[agent_name]/chats/[thread_id]` and `/workspace/agents/new` (custom agents), `/workspace/files` (the person's own files, kept across conversations), `/artifacts/view` (chrome-free window that renders one markdown artifact with the panel's own renderer), the `(auth)/{login,setup,auth/callback}` flow, `/start` (a newcomer sets their password; a script in the root layout's head takes the key out of the address first, and only `core/auth/password-link.ts` holds it; the reader's own links are in `core/auth/own-links.ts`, asked for only while `/api/features` carries `password_links`), and `/api/…` route handlers (e.g. `/api/memory`).
- **`components/`** — React components:
  - `ui/` — Shadcn UI primitives (auto-generated, ESLint-ignored)
  - `ai-elements/` — Vercel AI SDK elements (auto-generated, ESLint-ignored)
  - `workspace/` — Chat page components (messages, artifacts, settings)
- **`core/`** — Business logic, the heart of the app. [Its domains](../docs/repository-guidance-details.md#frontend-core-domains).

A presentation — the chips and archive action under an answer — is drawn from
`additional_kwargs.presented_files` on whichever message carries it, or from a
`present_files` tool call. Three producers write that tag: `present_files`, a
tool that presented what its call was asked to make (`bash` with a `present`
argument), and the runtime, which tags the turn's final assistant message when
the turn produced files nobody presented (also stamping
`presented_by: "runtime"`). `core/messages/utils.ts` reads the tag rather than
any tool name, so a new producer needs no client change; the present-files
group renders its first message's prose above the files, which is what keeps a
tagged answer readable rather than replaced by its own chips.

`core/streamdown/plugins.ts` keeps `singleDollarTextMath: false`: one `$` is
literal currency, while `$$` requests mathematics. Never restore single-dollar
math to repair literal LaTeX; it consumes currency amounts and their spaces.
Do not promote spans containing backslashes either: Windows paths and escaped
asterisks between amounts must remain ordinary text.

Double-dollar markers mid-line render inline; markers beginning a line open a
display fence. `normalizeLatexMathDelimiters` in `preprocess.ts` rewrites both
`\(...\)` and `\[...\]`. Join multiline inline spans onto one line so their
markers cannot become display fences and consume the next display block.
Single-dollar formulas intentionally remain literal. Currency regressions must
assert rendered behavior, never `textContent`: extracted DOM text can retain
currency while KaTeX displays a formula. Keep the absence-of-`katex` assertions in
`tests/unit/core/streamdown-currency.test.ts` and the assistant-bubble case of
`tests/e2e/user-message-plain-text.spec.ts`.

The chat mode is one dial, read in one place: `core/threads/run-context.ts`
answers which modes a model can offer (`offersReasoningMode`), which mode a
stored choice resolves to on it (`resolveChatMode`), the effort a picked mode
writes (`reasoningEffortForMode`) and what a run sends (`runFlagsForMode`).
Both pickers and both places that start a run derive from it; nothing else
reads the mode to decide behaviour. Plan mode is Ultra's alone and Reasoning
is offered only where the model honours `reasoning_effort` — the measurements
behind both are in the module comment. The unit test pins the table row by
row. The Pro and Ultra descriptions in both locales say what each mode does;
that is a convention, not a check, so change them with the table.

Historical report parsing, formatting, companion naming, native DOM/CSS and
translations belong to the provider package at
`backend/extensions/sources/hartmesh-legacy-report/`. The installed module mounts without
host React or UI imports, using shared host file controls and bounded raster
loading. Its bytes projector uses the existing extension lifecycle and generic
artifact route; the compatibility query is an installed declaration. Missing or
disabled adapters leave ordinary source access. Provider packaging/configuration
must explicitly install and activate it; the core has no special activation path.

The package preserves the 10rem container-based KPI floor. Keep the monetary
one-line, own-tile and overflow assertions in
`tests/e2e/business-report-card.spec.ts`; box width alone and zero overflow do not
prove that figures remain readable. Domain unit tests use the real independent
mount and actual host controls; production browser tests load its real assets.

`core/extensions/filing.ts` resolves an optional versioned, synchronous installed
file-collection callback. Its input is an immutable path/destination/presented
snapshot and its output is a validated single collection component. Invalid,
throwing or conflicting decisions use no collection. No callback grants file
eligibility or expands directories. Filing mutations wait while plugin discovery
is pending or failed, so uncertainty cannot silently change a destination.

_My files_ (`/workspace/files`, `core/files/`) is per user and mounted in all
their sandboxes at `/mnt/user-data/files`. Keep copies exact bytes and avoids
overwriting with the next `_N`. Shared host cards keep eligible available exports;
the panel keeps open uploads or outputs (`canKeepInMyFiles`). Both use
`useSaveToMyFiles` outside static/mock mode. It keeps each path, names the
destination once and reports partial failures without undoing earlier copies.
Installed filing contributions supply collection hints; Files/Shared clients
receive explicit folders. To present a personal file, copy it into outputs.

_Company shared_ (`?tab=shared`, `core/shared/`) lists company-visible copies and
mounts read-only at `/mnt/user-data/shared`. Card and panel actions publish
selected exports or the open file via `useShareWithEveryone`. My files shares
from More and shows its receipt on the same page. Installed contributions own
collection policy; only the compatibility package recognizes its historical
flat personal folder. Nested and arbitrary personal folders are private.
Collection names are untranslated data.
A new copy returns `201`. Undo requires advertised Shared removal, `can_remove`,
publication ID and original revision for every new copy. Reuse operation IDs
on retry. Ordinary storage shows success without Undo. My files rows use
`shared`; detail reads the selection again. Stop sharing uses its publication
ID and, in managed storage, shared revision. Ordinary DELETE checks the
publication ID precondition.
A `200` identifies an existing copy with the same bytes. Show the already-shared
notice with a link to Shared, and exclude that copy from Undo. Repeat clicks
always consult the Gateway. Shared rows show the publication time and publisher
resolved to a display name. The native browser offers Remove only after the
Gateway advertises it and a fresh selection confirms the caller's authority
and supplies its identity. Keep a personal selection independent of list
refreshes and cutoffs. Its URL keeps the folder and row. PDFs render passively
in a lazy browser worker. Keep the original download available.

Files filters inspect only loaded name/path metadata, with Unicode-normalized
case matching and deterministic Name/Newest ordering (`core/file-areas/selection`).
Each mounted tab owns its filter/order; navigation resets them. Shared's newest
order uses publication time, falling back to modified time. Found and truncated
counts use the loaded array, and no matches is distinct from empty storage.
Mobile name cells also show the folder. Keep original file objects and paths for
downloads, Share, Delete and publication-ID Remove; never mutate query data.

Web search in AI models reads versioned snapshots of `/api/ai-models/web-search`.
Failed reads keep rows and drafts with Retry; edit only after a successful read.
Search key changes leave the model cache alone; company key changes refresh it.
Keep search keys out of query caches. The search dictionary is loaded only with
the lazily loaded model settings section. `openSearchLayer` returns to an open
Web search page; it switches before history does, so no outdated page shows.

Remove and Undo pass the displayed file's `publication_id` to DELETE as
`expected_publication_id`; a 409 requires refreshing and choosing the current
publication. Null explicitly identifies an operator-placed file. Only older
Gateways omit the field; that compatibility path retains server-side locking and
authorization but cannot fence an action against its earlier displayed identity.

Technical screens (token counts, Subagents, Spaces, the row Custom agents) wait
for the server's yes for this person: `useWorkspacePresentation().technicalScreens`
from `/api/features`, `useTokenCounts()` from `/api/models`. No answer hides
them; never read a role or `ui.profile` for it. `offeredSections` lists what
Settings offers, late rows last. The address of a section that isn't offered
says so: loading, then an error or the sentence. Hiding is presentation, not
authorization; the API remains the authority for every operation.
Runtime product identity comes from the public `/api/v1/auth/product-identity`
(`core/product/server.ts`). Layouts pass one complete validated snapshot to
`RuntimeProductProvider`, i18n, titles/icons and entry pages. Public identity has no provider. Pack images are optional. Paint panel and page logo variants before hydration. Keep legacy and payload validation separate. Retain admitted identity on
failure; fresh failures show unavailable. See [contract](../docs/RUNTIME_PRODUCT_IDENTITY.md).

About waits for the reader and feature discovery, shows the version, and
shows provider support and Markdown only to administrators. Keep sign-in
provider names separate. Account reuses existing sign-in, password and export APIs.

`providerForReader` gates provider display by the verified session's system role.
Read support via `useBranding`. `usePublicProvider` checks role only.
[Auth UI](../docs/repository-guidance-details.md#authentication-ui) shows public
product identity. Support links use validated HTTPS without a referrer. Sidebar
branding uses product identity. Titles append the product name after discovery.
Keep session recovery and the index's pure route control outside private admission.
Uncertain SSR auth keeps the provider path; new SSR scope conflicts retire it
until a full reload, including when later SSR responses become uncertain again.
Files URLs carry the tab and preview. Workspace dialogs share a history stack.
Keep the original handle for interrupted Home writes and check by GET. A clean
retry keeps the chip and takes a new handle.

The skill-creation route displays its own instructions.

- **`hooks/`** — Shared React hooks
- **`lib/`** — Utilities (`cn()` from clsx + tailwind-merge)
- **`styles/`** — Global CSS with Tailwind v4 `@import` syntax and CSS variables for theming
- **`typings/`** — Ambient TypeScript declarations
- `src/env.js` owns environment validation

More specific `AGENTS.md` files under `src/` contain the frontend sections split from this file.

## Code Style

- **Imports**: Enforced ordering (builtin → external → internal → parent → sibling), alphabetized, newlines between groups. Use inline type imports: `import { type Foo }`.
- **Unused variables**: Prefix with `_`.
- **Class names**: Use `cn()` from `@/lib/utils` for conditional Tailwind classes.
- **Path alias**: `@/*` maps to `src/*`.
- **Components**: `ui/` and `ai-elements/` are generated from registries (Shadcn, MagicUI, React Bits, Vercel AI SDK) — don't manually edit these.

## Environment

Backend API URLs are optional; an nginx proxy is used by default:

```
NEXT_PUBLIC_BACKEND_BASE_URL=http://localhost:8001
NEXT_PUBLIC_LANGGRAPH_BASE_URL=http://localhost:8001/api
```

Leave these unset for the standard `make dev` / Docker flow, where nginx serves the public `/api/langgraph/*` prefix and rewrites it to Gateway's native `/api/*` routes.

A dev server on another host than localhost: [`DEER_FLOW_DEV_ALLOWED_ORIGINS`](../docs/repository-guidance-details.md#frontend-dev-server-on-another-host).

## Resources

- [LangGraph Documentation](https://langchain-ai.github.io/langgraph/)
- [LangChain Core Concepts](https://js.langchain.com/docs/concepts)
- [TanStack Query Documentation](https://tanstack.com/query/latest)
- [Next.js App Router](https://nextjs.org/docs/app)

## Contributing

Follow the existing `src/` structure, type and handle errors, and update guidance
when architecture or commands change. Run `pnpm check` before committing.
Tests: `tests/unit/` (`pnpm test`), `tests/e2e/` (`pnpm test:e2e`).

`pnpm perf:check` checks `/login`, New chat and static-demo JS/CSS sizes in
`.next/performance-results.json` against `performance-budgets.json`. Fix route
ownership or split points before documenting and reviewing budget increases.
The frontend build job in CI runs the script with `--built`: it fails when
English New chat links the Chinese dictionary and checks no budget. Lint
refuses a static import of `zh-CN` or `*-zh`: Chinese words outside
`Translations` reach components through `localeWords` in
`core/i18n/locales/chinese-words.ts`. It throws in a unit test that reads them
unloaded: import `core/i18n/locales/zh-CN` in that test.
A synth conversation's parts load through `chats/synth-parts.ts`; do not import
them statically into the chat page.
Defer `ConversationHeader` actions, account theme sync and server search results.
Recheck cold New chat and route budgets on Next.js or Turbopack chunking changes.
Browser bundles get `src/core/langsmith-stub.js` in place of `langsmith`; alias any
new specifier `@langchain/core` imports. `globals.css` has no class safelist, so
write class names whole.

Attention polls human requests every 30 seconds. Scope counts and pages to current
access. Open WorkPanel in place, keep the list mounted, and mark the addressed
revision read once. Preserve draft revisions and retry identity. Saving an answer
never runs work. Resume requires a separate command.

Guides: [chat apps](src/components/workspace/channels/AGENTS.md),
[Telegram](src/core/telegram-bots/AGENTS.md).

Managed storage UX uses the existing account-and-role-scoped features query:
`useStorage` fails closed for absent/malformed/failed answers and polls personal
preparation and faults every 15 seconds; `useSeats` ignores the actual storage-off zero-seat
envelope. HTTP clients retain structured refusal metadata and presentation maps
it with the current locale. Personal readiness never closes Shared. Files retries
busy reads every five seconds and retries recovery at most once per failure
episode, with manual Retry available. First-message capacity refusal remains
sticky; other send refusals retire after newer valid discovery. Composer recovery
restores only the captured attempt, preserves subsequent edits and excludes
failed attachment chips without blocking text-only Send. Native download frames
capture the account `FileActionLifetime` signal; component retirement fences
notices without canceling same-account navigation's streamed transfer. Unknown download outcomes need a manual link retry. Avoid a second GET or buffered Blob.
Use `playwright.auth.config.ts` for registration. Replay fixtures SSR-redirect Login.
Retry a failed fetch once for conversation metadata GET and history POST. Unknown
identity locks the composer. Reload restarts both reads.
Ordinary sends track admission beyond SDK `submit()` resolution. Private input
and empty-metadata identities track thread-create and run errors without wire
tokens. Stop captures its attempt and blocks new sends. A failed cancellation
remains uncertain. Propagate text/file admission errors to PromptInput. Clear
drafts/references and release captured browser Files only on confirmed admission.
A sign-in at a service keeps the box's text and files
(`core/threads/kept-draft.ts`): taken once, by the same account, in time;
dropped on send and account exit, swept in open pages. A lost session leaves
through `core/auth/session-lost.ts`.
`instances/job-card.tsx`: claim the conversation before noting a file.

Browser mocks use `tests/fixtures/product-gateway.mjs` for identity and legacy
selection (other routes 503). [Keep real outage tests](../docs/RUNTIME_PRODUCT_IDENTITY.md).
PR hydration smoke uses different server and browser zones.

An admitted composer send anchors its visible human row until reader input.
Keyboard Stop returns focus when the same composer is ready and focus has not moved elsewhere.
History, replay and busy-run inputs never initiate that anchor.

All devices share `components/workspace/file-browser` for workspace and agent Files.
Negotiate operations per source. Read legacy Gateways via authorized file lists. Recheck
restored paths. Scope history to account memory. Never retry refused versioned operations
by path. [Files and snapshots](../docs/STORAGE_SPACES.md#workspace-files).

Fold marked members after authorized discovery and collection reads. Link by snapshot and
member publication IDs. A conversation with a synth is never published; one published
before still opens and continues. Undo sends the exact receipt and created IDs. Attribute copied
turns by verified thread seed IDs. Bind continued upload paths to account, thread and confirmed
answerer. Retry the same transport request. A new answerer needs a new click.

Pop the active dialog on successful navigation. Settings keeps URL
and export histories apart; leave via `leaveSettingsThen`. Connections shares plain service tiles across
catalogue rows. Legacy providerKeys links open settings/ai-models for admins.
Use settings/low-row.tsx for switches with inline errors and grouped links.
Text: core/i18n/locales/{ai-models,people}-{en,zh}.ts. Scroll forms between fixed headers and footers.
Key actions use the displayed version. Match model choices by company source
and model ID. Keep replacements in component state until the stream ends or
the administrator leaves. Never cache drafts or made links in query data or history.
AI model alerts use the admin summary. Scope dismissal to account and notice
ID. Keep settings actions in live chat only. Load full model dictionaries
only inside the dynamic settings section.
`core/models/use-chat-choice.ts` holds a chat's model and thinking time, once the
server keeps them: `backend/docs/CHAT_MODEL_CHOICE.md`.

PeoplePicker uses discovery mode for hints, keyboard and debounce.
Scope directory reads to the active account and its permissions.

[Workspace UI](../docs/repository-guidance-details.md#workspace-ui).

Native checkboxes and radios share the selection styles in `styles/globals.css`.
Wrap a visibly labeled choice in a native label so its entire row is pressable.
The input itself supplies the target when it only has an accessible name.
Keep recent chats as direct list items in both layouts of `VirtualThreadList`;
place pagination after the list.

Returned files dock at 1280 px. Keep transient file previews resizable.

CI runs the stylesheet budget on every frontend build. One Tailwind file serves
all pages: it scans every non-Markdown file here, comments included, and
`scripts/postcss-drop-color-mix-fallbacks.cjs` drops the fallbacks no supported
browser paints.

<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
