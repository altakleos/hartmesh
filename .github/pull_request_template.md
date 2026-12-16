<!-- Reference a related issue with #123. Use Fixes / Closes / Resolves to
     auto-close it on merge. Delete this line if the PR doesn't reference an issue. -->
Fixes #

## Why

<!-- Why are you opening this PR? Cover two things:
       - The trigger — what made you write this? A bug you hit, a feature you need,
         tech debt, or a prod issue?
       - The pain being addressed — user-facing problem, or what it unblocks.
     For non-trivial features, please open an issue/discussion first to align on
     scope before writing code. -->


## What changed

<!-- Describe the change from a user's / caller's perspective, not as a code diff. e.g.:
       - "Settings now has a 'Custom endpoint' field, off by default"
       - "Backend /api/chat gains a `stream` flag, defaults to false"
       - "Default model changed from X to Y — existing users notice on first run" -->


## Surface area

<!-- Check every box that applies. Reviewers use this to scope the review. -->

- [ ] **Frontend UI** — page / component / setting / interaction under `frontend/`
- [ ] **Backend API** — endpoint / SSE event / request-response shape under `backend/app`
- [ ] **Agents / LangGraph** — agent node, graph wiring, `langgraph.json`, or prompt change
  - Prompt-layer self-check: for every data source in the new text, what is its trust level, and which channel should it ride? Model-supplied or user-influenceable values belong on the untrusted, sanitized data channel (e.g. the task `HumanMessage`) — never interpolated into framework-owned system text, even neutralized.
- [ ] **Sandbox** — `docker/` or sandboxed execution
- [ ] **Skills** — change under `skills/`
- [ ] **Dependencies** — new/upgraded entry in `backend/pyproject.toml` or `frontend/package.json` (say what it buys us)
- [ ] **Default behavior change** — changes existing behavior without the user opting in (default model, default setting, data shape)
- [ ] **Docs / tests / CI only** — no runtime behavior change


## Screenshots / Recording

<!-- If you checked "Frontend UI", attach screenshots showing the entry point —
     where users discover the change — not just the feature in isolation.
     Before/after is best for behavior changes. Short GIFs welcome. -->


## Bug fix verification

<!-- Skip (delete) this section if this PR is not a bug fix.

     Bugs should be encoded as a failing test that goes red before the fix.
     Confirm:
       - Test path that reproduces the bug:
       - Did it go red on `main` and green on this branch? (yes / no)
       - If a red test wasn't cheap to write, explain why and what you did instead. -->


## Validation

<!-- Record checks actually run and their outcomes. Before publication, check
     affected contracts and obtain independent review. Follow the
     [verification workflow](../CONTRIBUTING.md#testing).
     Frontend product changes: cd frontend-hm && pnpm check, plus focused tests
     with pnpm rstest run <pattern>. Reuse unchanged passing checks and parent CI.
     Merge requires fresh successful applicable CI on the exact published head,
     preserving every existing required gate. -->


## AI assistance

<!-- Required on every PR. Include review tools. Keep private links and data out. -->

**Tools used** <!-- Name the tools or write "none". -->

**How they were used** <!-- Describe their roles in implementation, testing and review. -->

### Review confirmation

<!-- Before enqueueing or merging, complete either option for the exact PR head.
     Renew after a head change. See CONTRIBUTING.md → AI assistance disclosure. -->

**Reviewed head** <!-- Full commit SHA -->

- [ ] **Human confirmation.** I have read and understand every line of this change and take responsibility for it.
- [ ] **Independent AI panel.** All independent reviewers approved this revision. Their assessments are recorded below.

<!-- For the panel option, leave the human box unchecked. Use the best available
     models for distinct perspectives. Collect separate assessments before discussion.
     Explain model selection and list each model, scope and verdict.
     Summarize material findings, resolutions and limitations. -->
