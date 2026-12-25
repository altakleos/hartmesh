# Repository guidance details

Detail moved out of the root `AGENTS.md` so every directory-scoped guidance chain stays within the budgets in `scripts/check_agent_guidance.py`. These rules still apply; the root guide links each section.

## Third-party extensions

Third-party extensions come from the operator-controlled `plugins:` list in
`config.yaml`, never API-writable `extensions_config.json`: they import code
with Gateway privileges and must be trusted. They contribute middleware,
lifecycle observers, Gateway services, routers and experimental full-stack
plugins. Manage them with `deerflow extensions` or `make extension-*`; restart
required. See [the extensions guide](../backend/packages/harness/deerflow/extensions/AGENTS.md).
The upstream reference manual is under `frontend/src/content/{en,zh}/harness/extensions/`.

## Estate CI pilot

The frontend unit-test workflow accepts an optional `runner` label and defaults
to `ubuntu-latest`. An estate caller must arrange worker provisioning and retirement.
Checkout credentials are not persisted; the test workflow grants `contents: read`.
Infra work item `estate/O472` qualified this path with a disposable 4 CPU / 4 GiB
VM registered for one job: [3,950 tests passed](https://github.com/altakleos/hartmesh/actions/runs/48683374396/attempts/4).
The initial pilot's runner and VM were removed after evidence collection.

## Skill review and CI waivers

Skill review: `skills/public/skill-reviewer/` is the read-only reviewer using
`review_skill_package` and `contracts/skill_review/`. Model-visible data is
compact and tag-neutralized; raw payloads stay in artifacts. See the backend
guide for activation and skill-creator boundaries.

CI waivers (`.github/skill-review-waivers.v1.json`, enforced by
`scripts/review_changed_public_skills.py`) come only from the trusted base
manifest, bind one error to its file SHA-256 and expiry, stay visible, and never
waive blockers. An entry may preapprove future full-file hashes, effective once
that manifest lands in the trusted base. Merge the waiver before changing the
skill, then promote the consumed hash to `file_sha256`.

## Extension make targets

```bash
make extension-install SOURCE=...  # Install and enable a trusted Python extension
make extension-upgrade SOURCE=...  # Replace an installed extension and keep its config
make extension-list                # List configured Python extensions
make extension-enable NAME=...     # Enable an installed extension (restart required)
make extension-disable NAME=...    # Disable without uninstalling (restart required)
make extension-remove NAME=...     # Remove package and config entry (restart required)
```

## HartMesh pnpm wrapper

HartMesh host calls use `scripts/pnpm.py --project frontend-hm --`: it prefers
direct pnpm, falls back to Corepack, and resolves executable paths before
changing to that project. The no-selector form retains `frontend/` for upstream
compatibility. `make frontend-config` initializes the product's ignored `.env`,
preserving an existing destination or migrating the old app's settings.

## Authentication UI

Sign-in, initial setup and the return from company sign-in share the plain
`AuthPage` wrapper. Translate sign-in refusal codes in the UI. Password login
maps the HTTP status and credential code to user-facing copy. Keep form payloads,
session cookies and the validated destination path on the existing auth flow.

The shared outage uses the existing setup-status check on sign-in and existing
session probes inside the workspace. The verified public identity is the only
source of the product name. During a cold outage an unavailable identity leaves
the heading and title unnamed. See `frontend-hm/playwright.auth.config.ts` for
the production-mode fixtures for known and unknown identity states. The latter
uses a separate loopback Gateway so a cold outage can run alongside other tests.

## Scheduled-task notes

- `scheduler.tool_enabled` (default off) offers owner-bound schedule tools only
  through Gateway capability admission. Interactive turns create/manage their
  schedules; scheduled turns can request stopping only their own schedule.
  Per-occurrence goal success does not end a recurring schedule.
- The scheduled-task MVP adds a workspace page at `/workspace/scheduled-tasks` plus a
  background scheduler gated by `config.yaml -> scheduler.enabled`.
- Scheduled runs are non-interactive: `ask_clarification` is excluded. `non_interactive`,
  `disable_clarification`, and `github_token` are honored only for internally-authenticated
  callers; client-supplied copies are dropped.
- Busy occurrences persist as `queued`; `scheduler.queue_timeout_seconds` bounds the wait.
  Do not reintroduce skip-on-overlap.

## Skill script tests

Skill-creator tests must preserve YAML values/body, restore bytecode settings,
and check invalid metadata through offline CLI subprocesses.
Public skill script regressions live in `tests/skills/` and run in Skill Review CI
independently of package review. Exercise dependency fallbacks with the optional
import unavailable and mock HTTP transport to keep tests offline.
Video, podcast, and chart-visualization CLI failures exit non-zero;
diagnostics on stderr, success URLs on stdout; test offline.

## Frontend core domains

In `frontend-hm/src/core/`. Domains include `threads/` (creation, streaming, state), `api/` (LangGraph client singleton), `agents/` (custom agents), `subagents/` (runtime worker catalog and administrator mutations), `auth/` (authentication), `artifacts/`, `artifact-delivery/` (run-scoped undelivered-file verdicts, from the stream while the page that heard them is open and from `GET .../runs/{run_id}/delivery` afterwards, so the correction survives a reload), `files/` (the person's own files: list, open, remove, and keeping a conversation's file there), `channels/` (IM connections), `turn-progress/` (the stage a running turn reports, and the activity row's label from it; a client-made upload placeholder never counts as model output), `i18n/` (en-US, zh-CN), `settings/`, `memory/`, `skills/`, `messages/`, `mcp/`, `models/`, `input-polish/` (pre-send draft rewrite API), `voice-input/` (browser speech recognition and operator-configured recording; ordinary writable composers opt in, and account or draft changes discard pending audio), `suggestions/`, `tasks/`, `todos/`, `tools/`, `workspace-changes/` (run-scoped changed-file summaries and diff fetching), `config/`, `notification/`, `product/` (the deployment's product name), plus rendering helpers (`rehype/`, `streamdown/`) and `utils/`.

## Frontend dev server on another host

To reach a dev server on anything other than localhost — a LAN address, or a proxied hostname — list the host in `DEER_FLOW_DEV_ALLOWED_ORIGINS` (comma-separated; a full URL is reduced to its host). It feeds Next's `allowedDevOrigins`, which gates `/_next/*`, fonts, and HMR. Without it those requests get a 403 and the page renders server-side but never hydrates, so nothing on it — including the login form — responds. Development only; production builds ignore it.

## Workspace UI

Settings rows reuse section queries and permissions. Connections and chat
reconnect cards share account and role queries. Only the workspace return
handler consumes sign-in outcomes. Read service details and category order
from the catalogue response. Split setup emphasis before filling placeholders.
Use the shared service tile and example pack for tests. Add by address uses
the MCP config API.

A tool message's `artifact.service_notice`
(`frontend-hm/src/core/connections/service-notices.ts`) shows a block card
beside the reconnect cards, and a line about held-back items beneath the
turn's final answer (`components/workspace/connections/service-notices.tsx`).
An administrator's sentence renders only after the connections view confirms
the role. `approvals_address` adds the always-allow sentences to a person's own
connection window, the disconnect confirmation and the dialog for connecting
on the company's behalf, never to the chat's reconnect card.

Shared workspace chrome uses the theme tokens in `frontend-hm/src/styles/globals.css`. Use the
semantic surface, text and status colors and the shared control target. Use Dialog
for modal forms and confirmations and keep the footer in view as content scrolls.

Workspace navigation owns its 1024px breakpoint and persists the desktop open
state. Only Recent chats scrolls. Keep the account dialog outside the mobile
sheet so navigation dismissal cannot retire it. The initial outage page uses
the existing auth probe and browser-local logout.

### Appearance themes

Named palettes live in `frontend-hm/src/core/appearance/themes.json`. The inline appearance
script applies a remembered palette before hydration; theme consumers read the
palette ground through `useAppearanceGround`. The browser's light/dark choice
continues to use next-themes. A single shipped theme keeps the existing
Appearance UI. Run `pnpm exec playwright test -c playwright.themes.config.ts`
to exercise the chooser against the test-only catalogue.
