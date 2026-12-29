# Memory Backends

Each subfolder under `agents/memory/backends/` is a pluggable memory backend. Swap the active one by changing one line in `config.yaml` - no deer-flow core changes required.

- `deermem/` - the default backend (deer-flow's own: structured facts + JSON storage).
- `noop/` - an empty backend and the **template** to copy when adding a new one.
- `openviking/` - optional remote backend using the official
  `langchain-openviking` package (`memory.mode: middleware` only; supports
  single-user `owner_user_id` + `api_key_env` and fail-closed multi-user /
  multi-tenant isolation via `user_credentials` or `credential_provider` with
  optional `tenant_id` and `client_pool`).
- `honcho/` - optional remote Honcho backend over HTTP: user-model memory (representations built by Honcho's server-side deriver; no local LLM calls). Workspace-per-user isolation with per-user overrides.

This guide tells you **which files to touch** when you change, swap, or add a memory system. Paths are relative to `backend/` unless noted.

---

## Table of Contents

- [Add a New Backend](#add-a-new-backend)
- [Switch the Active Backend](#switch-the-active-backend)
- [Backend Contract](#backend-contract)
- [Do Not Modify](#do-not-modify)
- [Common Pitfalls](#common-pitfalls)
- [Reference](#reference)

## Add a New Backend

Copy `noop/` to `backends/<yourname>/` and edit three files in this folder plus two outside it.

| File | What to change |
|---|---|
| `backends/<yourname>/config.py` | Declare your config fields + `from_backend_config` (parse `backend_config`; read `storage_path` from it - **do not import deer-flow path helpers**) |
| `backends/<yourname>/<yourname>_manager.py` | Rename the class; parse config in `model_post_init`; implement `from_config` + the tier-1 abstracts (`add`/`get_context`); override tier-2/3 methods as needed (see [Backend Contract](#backend-contract)) |
| `backends/<yourname>/__init__.py` | `MANAGER_CLASS = YourManager` (relative import) |
| `config.yaml` (repo root, parent of `backend/`) | `memory.manager_class: <yourname>` + your knobs under `memory.backend_config` |
| `packages/harness/pyproject.toml` | **Only if the backend needs external libs**: declare the dependency; add `[tool.uv.sources]` for vendored source. Otherwise `uv sync` purges it (see [Common Pitfalls](#common-pitfalls)) |

See the docstring at the top of `noop/noop_manager.py` for the full 6-step walkthrough.

## Switch the Active Backend

Edit `config.yaml` (repo root) only:

```yaml
memory:
  manager_class: <name>        # deermem / noop / <yourname>
  backend_config: { ... }      # that backend's private config
```

Then **restart deer-flow** - the memory manager is a process-level singleton; a running process does not hot-reload config or backend code.

## Backend Contract

### 1. The three-tier contract

`MemoryManager` is a pydantic `BaseModel` (not a bare ABC). Methods are tiered:

- **Tier 1 (abstract)** -- `add` + `get_context`: every backend MUST implement (write + read-inject are the backend's fundamental duties; missing one is caught at instantiation).
- **Tier 2 (management, with defaults)** -- `add_nowait` (delegates to `add`), `search` / `search_memories` / `get_memory` / `clear_memory` / `import_memory` / `export_memory` / `delete_memory` (default `raise NotImplementedError`), `shutdown_flush` (default `True`). Override the ones your backend supports. `bind` and `remove` also belong here, and go together ([7](#7-memories-by-name-optional)).
  - `add_nowait` gets the messages a compaction is about to remove. A backend that remembers how far it learned a conversation may add `conversation: list[Any] | None = None` to its signature: the whole conversation in its own order, redacted, to look that position up in. It is only passed to a backend that names it (`**kwargs` is not enough), and is `None` when the order is not known. Learn everything unless the position is found.
  - The host leaves out of `add` and `add_nowait` what was said before the person cleared that memory, so a backend need not. Human messages say in `additional_kwargs["accepted_at"]` when they were accepted, and a reply carries the time of the message it answers (ISO 8601; `None` or missing: not known). Do not show it to a model. If `clear_memory` is overridden, the host records the clearing before it calls it, also if the call then fails.
  - An import that is stored counts as clearing too. Raise `NotImplementedError`, `ValueError`, `MemoryConflictError` or `MemoryCorruptionError` from `import_memory` only if nothing was stored; after any other error it counts as stored. An error that carries an attribute `nothing_stored` is taken at its word instead: set it to `True` for example on a time limit that ran out before the store, and to `False` on one of the four that comes after it. If `import_memory` returns the same document that `get_memory` returned before, apart from `version`, `revision` and `lastUpdated`, it changed nothing and does not count.
  - `settle_writes(user_id=...)` (default: nothing) is called before a custom agent is deleted. Override it if you keep a memory in the agent's folder: return once the writes under way have ended, or raise.
- **Tier 3 (optional hooks, with defaults)** -- `warm` (default `True`), `reload_memory` / `create_fact` / `delete_fact` / `update_fact` (default raise), `on_pre_compress` / `on_turn_start` (default no-op).

A new backend implements `from_config` + `add` + `get_context` and overrides only what it supports; the rest inherits defaults. Signatures must match (parameter names, keyword-only args). `noop` is the minimal reference.

### 2. Return shape (critical, easy to get wrong)

`get_memory` / `export_memory` / `clear_memory` / `import_memory` return a dict that the gateway casts to the **DeerMem shape** (`MemoryResponse`: `version` / `lastUpdated` / `user` / `history` / `facts[]`). Your backend must return a dict this shape accepts, or:

- the data is silently dropped (pydantic ignores unknown fields);
- the frontend gets empty defaults and `lastUpdated=""` crashes the date formatter.

A non-DeerMem backend maps its native records (e.g. `{"results": [...]}`) into this shape via a small adapter helper.

### 3. Tier-3 hooks (contracted, no `hasattr` probing)

`create_fact` / `delete_fact` / `update_fact` / `reload_memory` / `warm` are tier-3 hooks ON the base contract (with defaults). Callers (gateway / client / tools) invoke them directly and catch `NotImplementedError` for unsupported backends -- no more `hasattr` probing.

- `create_fact` / `delete_fact` / `update_fact` - the frontend's add/delete/edit-fact buttons. Default raises (caller returns 501).
- `reload_memory` - the frontend's reload button (caller falls back to `get_memory` on `NotImplementedError`).
- `warm` - one-time warm-up at gateway startup (default `True` = nothing to warm).

Implement the ones your backend supports; the rest inherit the default raise.

### 4. Portability (the golden rule)

> [!IMPORTANT]
> A backend talks to the host through **two channels**: (1) the contract (`manager.py`, with `names.py`), and (2) the `backend_config` dict. The **only** `from deerflow` imports allowed anywhere in your backend folder are the contract's: the ABC line in `<name>_manager.py` and, if you keep a memory under one id ([7](#7-memories-by-name-optional)), `memory_text`:

```python
from deerflow.agents.memory.manager import MemoryManager  # and the contract's names and errors you use
from deerflow.agents.memory.names import memory_text  # only if you need it
```

Change those lines (and only those) to port the backend to another agent. **Do not import deer-flow path helpers, config singletons, or models** - get `storage_path` and everything else from `backend_config`.

### 5. What the host provides

The factory (`manager.py::get_memory_manager`) resolves the backend class, injects `storage_path` into `backend_config`, then calls `cls.from_config(backend_config, mode=cfg.mode, **host_hooks)`. The host hooks (passed as `from_config` kwargs, NOT in `backend_config`):

- `backend_config["storage_path"]` (str) - a writable state dir (the host's `runtime_home` by default, or whatever `config.yaml` sets). **Use this as your storage root.**
- `callbacks` (`MemoryCallbacks` | None) - observability; `on_memory_llm_call` merges trace metadata before your LLM call (langfuse), and adds the host's tracing callbacks when you pass the `model_name` of a model you built yourself (pass none for the host's own). Pass it to your LLM path; ignore if you don't trace.
- `should_keep_hidden_message` / `trace_context_manager` / `host_llm_factory` - other host hooks; consume in `from_config` if relevant.
- Plus whatever the user puts under `config.yaml::memory.backend_config` (your backend's own knobs).

Each backend's `from_config` consumes the hooks it needs (DeerMem does; noop ignores them).

### 6. Searching several memories in one call (optional)

`manager.py` has three kinds of name: `PersonMemoryName(user_id, agent_name=None)` for a single bucket of a person, `InstanceMemoryName(instance_id)` for what a persistent agent instance remembers, and `PersonInstanceMemoryName(user_id, instance_id)` for what one person has with one instance alone, which only a backend with the calls in 7 is given (DeerMem keeps it in the database). All take an optional `number` (see 7), which a backend without the calls there ignores. No name covers more than that. Without `agent_name` it is the main chat's bucket, **not** everything the person has as in `clear_memory`, so do not unpack a name into such a call.

`search_memories(query, memories, top_k=5, *, category=None, instance_readers=None)` looks through all of `memories` and returns the best `top_k` facts of them together. The default raises `NotImplementedError`; DeerMem and mem0 override it.

A backend with `bind` and `remove` (7) is given names that carry their present numbers, and no `instance_readers`: the host has admitted each instance's memory before the call, and checks again after it. Return each result with the name you were given, and fail on a result that belongs to none of them.

If yours does:

- Return facts as `search` does, each with `memory`: the name it was asked under, or the first one where several name one memory. Only your backend knows which names are the same place; count it once.
- Leave out `source` for a fact of an instance's memory, also of a person's with it. It can be the id of a conversation.
- Rank all facts by the same rule, and let only facts of `memories` influence it. Shuffling `memories` must give the same facts in the same order; only `memory` may differ, for a place named twice.
- A backend without `bind` and `remove` reads an instance's memory with `instance_readers[instance_id]()`, which returns what `get_memory` returns. A backend that keeps rows can take `to_rank()` and `found(rows)` of the same reader instead. The host admits each read; let what it raises through. Fail when a memory cannot be read: never answer with a part.
- Change nothing: no count of use either.
- Do not check who asks. `deerflow/agent_instances/memory_search.py` does, and nothing else calls you. It calls from a worker thread. What its own callers have to see to (kind of sign-in, permissions, event loop) is in `deerflow/agent_instances/AGENTS.md`.

DeerMem reads a memory in the database with `to_rank` of its reader or storage and any other one as `get_memory` does, and uses `rank_items` alone (no index, no `retrieval_*` setting): facts that match, the more relevant first, then the more confident, then by memory and id.

A backend that overrides `search_memories` also gives runs in the middleware mode `memory_search`. That tool calls `look_up(query, top_k, *, user_id, agent_name)`, by default your `search`. The model is told whether nothing was found or nothing could be read, so override `look_up` if your `search` answers a failed read with an empty list, and raise `MemoryReadError` there.

### 7. Memories by name (optional)

Two calls let a caller say which memory it means. Override them together: a backend with just one of them is not built. `takes_names()` answers from the class alone. DeerFlow calls them for a person's memories when it runs with a database: it binds anew for each use and clears by `remove`. Persistent instances have a memory under such a backend, bound anew for each call after the host's own checks, with who wrote before each person's text. The Python client calls your backend without them. Of the bundled backends mem0 has them.

A name's `number` counts the clearings of that memory. `None` is its first name; for an instance's memory the number is its epoch, which starts at 1. Keep memories of different numbers apart.

`bind(*, write, read)` gives back a manager that writes to `write`, if one is named, and reads the memories in `read`. It does no input or output. `read` names at least one memory, each only once: raise `ValueError` for an empty one, and you may for a repeated one. A bound manager is commonly of the same class and shares the backend's client, though nothing requires it.

Refuse a kind of name you do not know, since there may be more kinds later: `bind` raises `ValueError`, and `remove` counts such a name among those left, never as removed.

On a bound manager:

- `add`, `aadd` and `add_nowait` go to `write`, as do those of `import_memory`, `create_fact`, `update_fact` and `delete_fact` that you have. If it is `None`, each one you have raises `MemoryManagerError`, also where you are set to log and drop a write that fails (mem0's `failure_policy.write` is such a setting).
- `get_context`, `search`, `get_memory` and, where you have it, `export_memory` answer from all of `read` together, as do `aget_context` and `asearch`.
- `user_id` and `agent_name` choose nothing. If you also take `conversation` in `add_nowait`, keep how far you learned it under the `write` name.
- `clear_memory`, `delete_memory` and `reload_memory` raise `NotImplementedError`; clearing is `remove`. Do not leave your own form of one in reach, where it would act by `user_id`.
- `close`, `shutdown_flush`, `forget_thread`, `cancel_by_agent` and `warm` raise `MemoryManagerError`; they are asked of the backend itself.

`remove(names)` deletes everything under each name. Try all of them, then raise `MemoryNotRemoved` once with those that are left, also where failed writes are dropped. A name that holds nothing is a success. The host waits 30 seconds and then counts every name as left; let the call go on, and expect the same names again.

If your service keeps a memory under one id, take the id from `memory_text(name)` in `agents/memory/names.py`. It is part of the contract, so importing it is allowed beside the line in 4. No two memories get the same text:

| Memory | Text |
|---|---|
| Main chat, first name (`number` `None` or 0) | `<account>` |
| Main chat, number n >= 1 | `<account>.main.<n>` |
| Custom agent, number n >= 0 (`None` is 0) | `<account>.agent.<agent in lower case>.<n>` |
| Persistent instance, epoch n >= 1 (`None` is 1) | `<instance>.bot.<n>` |
| Person with an instance, number n >= 0 (`None` is 0) | `<account>.with.<instance>.<n>` |

Only these parts are allowed: an account id of `A-Z a-z 0-9 _ -`, an agent name of `A-Z a-z 0-9 -` (written in lower case; `__default__` is the main chat), an instance id of 32 characters `0-9 a-f`, and a plain whole number. It raises `ValueError` for anything else.

## Do Not Modify

These are backend-agnostic. Don't touch them when swapping backends (unless you're changing the **shared contract**, which affects every backend):

| File | Role |
|---|---|
| `packages/harness/deerflow/agents/memory/manager.py` | ABC + factory + scanner |
| `packages/harness/deerflow/agents/middlewares/memory_middleware.py` | `after_agent` -> `manager.add` |
| `packages/harness/deerflow/agents/memory/summarization_hook.py` | summarization -> `manager.add_nowait` |
| `packages/harness/deerflow/agents/lead_agent/prompt.py` | `_get_memory_context` -> `manager.get_context` |
| `app/gateway/routers/memory.py` | HTTP endpoints -> `manager.*` (direct call + try/except `NotImplementedError`) |
| `packages/harness/deerflow/config/memory_config.py` | shared 4 fields (`enabled` / `injection_enabled` / `manager_class` / `backend_config`) |
| `frontend/src/components/workspace/settings/memory-settings-page.tsx` | frontend memory page (assumes DeerMem shape) |

> [!NOTE]
> The gateway and frontend are currently hard-coded to the DeerMem shape - that's why backends must return DeerMem-shape data (contract #2). Making them fully backend-agnostic is a larger refactor.

## Common Pitfalls

Lessons from integrating external backends:

1. **External deps must be declared in `pyproject.toml`.** A bare `uv pip install` is purged on the next `uv sync` / `langgraph dev`. Declare the dep (and `[tool.uv.sources]` for vendored source).
2. **Return the DeerMem shape.** Otherwise the frontend crashes with `Invalid time value` and your data is silently dropped. Build a small adapter helper to map your native records into it.
3. **Fact CRUD returns 501 if not implemented.** The frontend's delete-fact button reports `Operation 'delete fact' not supported`. Implement `delete_fact` (and friends) to fix it.
4. **Don't import `runtime_home`.** Read `storage_path` from `backend_config`. (The `noop` template shows the correct pattern; importing deer-flow path helpers breaks portability - contract #4.)
5. **Restart deer-flow after changes.** The manager is a process-level singleton; a running process does not hot-reload config or backend code.
6. **Cap `get_context` length yourself.** The host applies no token budget; the backend must truncate (DeerMem has `max_injection_tokens`; noop does not).

## Honcho Backend

The optional `honcho/` backend is a remote-only HTTP adapter for user-model memory over Honcho (self-hosted or via api.honcho.dev). Middleware mode is the default; tool mode is also supported (search is implemented) and retains passive writes via `MemoryMiddleware` (`requires_passive_writes_in_tool_mode = True`) so Honcho's server-side deriver keeps building representations from every turn (no local LLM calls).

**Configuration** (under `memory.backend_config`):

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `base_url` | str | `http://localhost:8000` | Honcho instance URL (e.g., `http://localhost:8000` or `https://api.honcho.dev`) |
| `api_key` | str | optional | API key for hosted Honcho; required if `base_url` is `api.honcho.dev`. Can use `$HONCHO_API_KEY` env var syntax. Requires `allow_insecure_http: true` when using plain HTTP |
| `allow_insecure_http` | bool | false | Allow HTTP (non-HTTPS) connections; needed for localhost development with api_key |
| `timeout_seconds` | float | `10.0` | HTTP client timeout (seconds) for calls to Honcho — read/write/pool; see `connect_timeout_seconds` for the connect phase. Must be finite and `> 0` |
| `connect_timeout_seconds` | float | `3.0` | HTTP connect timeout (seconds) for establishing the connection to Honcho. Must be finite and `> 0` |
| `workspace_prefix` | str | `deerflow-u-` | Prefix for isolated workspaces; each user gets one workspace named `{prefix}{sanitized_id}` |
| `workspace_overrides` | dict | `{}` | Map specific user ids to custom workspace names; overrides the prefix-based derivation. Values must be non-empty (parse error otherwise). Mapping several users to one workspace shares its search index across them (see Workspace Resolution) |
| `user_peer_overrides` | dict | `{}` | Map specific user ids to custom names for the user's own peer; overrides the stable-id derivation. Values must be non-empty (parse error otherwise) |
| `assistant_peer` | str | `deerflow` | Default peer name for the assistant when storing messages |
| `message_char_limit` | int | `8000` | Character limit per message; longer messages are truncated. Must be `> 0` (zero empties the write; a negative value is a Python suffix slice, not a cap) |
| `max_injection_chars` | int | `6000` | Character limit for injected memory into the system prompt. Must be `> 0` |
| `failure_policy.read` | str | `fail_open` | What a run does when recall (`get_context`, `search`) fails: `fail_open` (log and return empty) or `fail_closed` (rethrow). `get_memory`, which answers somebody who asks to see the memory, raises `MemoryReadError` under either |

**Workspace Resolution**: Each DeerFlow user maps to one Honcho workspace. The workspace name is derived as: `workspace_overrides[user_id]` (if present) else `workspace_prefix + sanitized_id`, where `sanitized_id` is a collision-resistant hash suffix (sanitize[:48]-sha256[:8]). Missing user fails closed to no memory. The default derivation is isolated per user; a `workspace_overrides` entry that maps several users to one workspace deliberately shares that workspace's **search index** across them (`search` uses Honcho's workspace-scoped `/search`, which has no peer filter), while `get_context` / `get_memory` remain peer-scoped.

**Tool Mode**: While tool-mode memory tools are not fully supported, the backend implements `requires_passive_writes_in_tool_mode = True` to retain passive writes via MemoryMiddleware while also enabling memory search through the `memory_search` tool.

## Reference

- **Template**: `noop/` - minimal implementation with full docstrings; copy and go.
- **Contract + factory**: `packages/harness/deerflow/agents/memory/manager.py` (`MemoryManager` base, `MemoryCallbacks`, `get_memory_manager` factory).
