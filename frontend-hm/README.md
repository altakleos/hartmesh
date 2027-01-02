# Hartmesh Frontend

Hartmesh's application lives in `frontend-hm/`, seeded from the DeerFlow UI
with Hartmesh's existing behavior preserved. It owns its source, dependencies,
and build. The sibling `frontend/` is a pinned upstream reference; it is not
part of this application's build. See [frontend isolation](../docs/FRONTEND_ISOLATION.md)
for ownership, upstream syncs, and validation.

## Tech Stack

- **Framework**: [Next.js 16](https://nextjs.org/) with [App Router](https://nextjs.org/docs/app)
- **UI**: [React 19](https://react.dev/), [Tailwind CSS 4](https://tailwindcss.com/), [Shadcn UI](https://ui.shadcn.com/), [MagicUI](https://magicui.design/) and [React Bits](https://reactbits.dev/)
- **AI Integration**: [LangGraph SDK](https://www.npmjs.com/package/@langchain/langgraph-sdk) and [Vercel AI Elements](https://vercel.com/ai-sdk/ai-elements)

## Quick Start

For a phone or computer on an existing HTTPS site, see [Install or remove the web app](../docs/WEB_APP.md).

### Prerequisites

- Node.js 22+
- pnpm 10.26.2+

### Installation

Run these module commands from `frontend-hm/`. Root commands select this app
through `scripts/pnpm.py --project frontend-hm --`.

```bash
# Install dependencies
pnpm install

# Initialize settings, preserving existing settings from the old frontend
python3 ../scripts/frontend_env.py
# Edit .env with your configuration
```

### Development

```bash
# Start development server
pnpm dev

# The app will be available at http://localhost:3000
```

### Build & Test

```bash
# Type check
pnpm typecheck

# Check formatting
pnpm format

# Apply formatting
pnpm format:write

# Lint
pnpm lint

# Run unit tests
pnpm test

# One-time setup: install Playwright Chromium browser
pnpm exec playwright install chromium

# Run E2E tests (builds and starts production server automatically)
pnpm test:e2e

# Build for production
pnpm build

# Start production server
pnpm start
```

The production container vendors the `packageManager`-pinned pnpm release into
a Corepack cache readable by non-root users. Container startup therefore
does not need egress to a package registry to resolve its toolchain.

## Site Map

```
├── /                                  # Workspace redirect (sign-in when signed out)
├── /workspace/chats                   # Chat list
├── /workspace/chats/new               # New chat
├── /workspace/chats/[thread_id]       # A specific conversation
├── /workspace/files                   # My Files and Shared
├── /workspace/agents                  # Custom agents
└── /workspace/scheduled-tasks         # Scheduled tasks
```

The [scope guide](../docs/FRONTEND_ISOLATION.md#product-scope) lists the remaining
routes and distinguishes backend API capabilities from product pages.

## Configuration

### Environment Variables

Key environment variables (see `.env.example` for full list):

```bash
# Backend API URL (optional, uses local Next.js/nginx proxy by default)
NEXT_PUBLIC_BACKEND_BASE_URL="http://localhost:8001"
# LangGraph-compatible API URL (optional, uses local Next.js/nginx proxy by default)
NEXT_PUBLIC_LANGGRAPH_BASE_URL="http://localhost:8001/api"
```

## Project Structure

```
tests/
├── e2e/                    # E2E tests (Playwright, Chromium, mocked backend)
├── e2e-docker-acceptance/   # Real production Docker application journey
└── unit/                   # Unit tests (mirrors src/ layout)
src/
├── app/                    # Next.js App Router pages
│   ├── api/                # API routes
│   ├── workspace/          # Main workspace pages
│   └── mock/               # Bundled demo API fixtures
├── components/             # React components
│   ├── ui/                 # Reusable UI components
│   ├── workspace/          # Workspace-specific components
│   └── ai-elements/        # AI-related UI elements
├── core/                   # Core business logic
│   ├── api/                # API client & data fetching
│   ├── artifacts/          # Artifact management
│   ├── config/              # App configuration
│   ├── i18n/               # Internationalization
│   ├── mcp/                # MCP integration
│   ├── messages/           # Message handling
│   ├── models/             # Data models & types
│   ├── settings/           # User settings
│   ├── skills/             # Skills system
│   ├── threads/            # Thread management
│   ├── todos/              # Todo system
│   └── utils/              # Utility functions
├── hooks/                  # Custom React hooks
├── lib/                    # Shared libraries & utilities
└── styles/                 # Global styles
```

## Scripts

| Command             | Description                           |
| ------------------- | ------------------------------------- |
| `pnpm dev`          | Start development server with Webpack |
| `pnpm build`        | Build for production                  |
| `pnpm start`        | Start production server               |
| `pnpm test`         | Run unit tests with Rstest            |
| `pnpm test:e2e`     | Run E2E tests with Playwright         |
| `pnpm format`       | Check formatting with Prettier        |
| `pnpm format:write` | Apply formatting with Prettier        |
| `pnpm lint`         | Run ESLint                            |
| `pnpm lint:fix`     | Fix ESLint issues                     |
| `pnpm typecheck`    | Run TypeScript type checking          |
| `pnpm check`        | Run both lint and typecheck           |

## Full storage browser test

The test sends Save to My files, Share with everyone and attachment upload
requests to the real Gateway handlers over HTTP. Its disposable managed volume
is backed by a 32 MiB tmpfs. The fixture needs a Linux mount and the installed
backend test dependencies. From the repository root, start it in a container.

```bash
docker run --rm --network host --tmpfs /storage-proof:size=32m,mode=1777 \
  -v "$PWD:/component:ro" -w /component/backend \
  -e PYTHONPATH=/component/backend:/component/backend/tests:/component/backend/packages/harness:/component/backend/packages/extension-api \
  -e UV_PROJECT_ENVIRONMENT=/tmp/storage-test-env \
  ghcr.io/astral-sh/uv:python3.12-bookworm-slim \
  uv run --locked --group dev pytest -q -s -p no:cacheprovider \
    tests/fixtures/storage_refusal_server.py -k sqlite --basetemp /storage-proof/pytest
```

Once `http://127.0.0.1:3420/health` responds, run from `frontend-hm` with
the Playwright browser dependencies installed:

```bash
pnpm exec playwright test -c playwright.storage-refusal.config.ts
```

Stop the fixture container when finished.

## Development Notes

- Uses pnpm workspaces (see `packageManager` in package.json)
- Webpack is the default development bundler until the upstream Turbopack PostCSS worker leak is fixed in a stable Next.js release (#5132). Set `DEER_FLOW_DEV_BUNDLER=turbo` to opt in to Turbopack for local diagnosis, or `DEER_FLOW_DEV_BUNDLER=webpack` to select Webpack explicitly. Reconsider the default after the stable fix is verified on macOS arm64 and Linux.
- Environment validation can be skipped with `SKIP_ENV_VALIDATION=1` (useful for Docker)
- Backend API URLs are optional; nginx proxy is used by default in development

## Synth workflows

### Synth interface components

The synth list keeps Mine and Shared with me independently readable. A synth
card is one link in the list and one native checkbox target in multi-share mode.
The selection bar sits outside the scrolling list. The restricted provider
wording and support link use the signed-in person's system role.

Use the shared colleague picker for sharing and hand-over. The share dialog
chooses its add-only or bulk controls from the number of synths it receives.
A successful response keeps its result in the same dialog, and callers may
supply a return action and focus target.

A synth detail keeps the same header across its four addressed tabs. The URL
selects the visible panel, and the tab row uses one keyboard stop. Resume on
the header uses the same lifecycle action as Settings.

### Synth creation

`/workspace/synths/new` owns creation and validates before writing. Its examples
and confirmations use the shared dialog. Its workspace navigation guard applies
to in-app menu links while an editable draft exists. The operation ID and exact
body survive unconfirmed sends. The first conversation consumes the `welcome`
flag to prefill and focus the composer once it is ready.

### Conversation components

The people dialog owns its list, add choices and confirmation views.
`ShareDialog` optionally hands control back to that dialog after sharing a
synth. The participant and sharing APIs keep their normal authorization.
The paused-conversation notice reuses the lifecycle action provider
and its receipt so retries keep the same operation identity.

The first synth offer belongs to the owned ordinary chat. It uses the saved
offer answer separately from the first-reply preference and anchors under
the earliest finished reply once the earliest history is present.

## License

MIT License. See [LICENSE](../LICENSE) for details.

## Scheduled tasks

The task and conversation selection live in the URL. The task page pages the
existing history endpoint and refreshes independently of history selection.
Workspace navigation dialogs opt into `WorkspaceDialogHistory`. The task page
accepts both previously issued addresses and the current URL parameters.

When a reply stops midway through a tool call, its planned actions do not run.
The conversation and task history show the interruption. Earlier actions may
have finished. Review their results before deciding whether to continue.

A terminal subtask can carry a partial result and the structured stop reason
`model_stream_interrupted`. Use the reason for the interruption label and keep
earlier results readable. Scheduled goal runs store the code on unmet receipts,
while runs without a goal store the host's failure sentence.
