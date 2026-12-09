### Agent System

Web runs may supply `context.locale` (`en-US` / `zh-CN`) as a response-language
preference; explicit user language requests win. DynamicContext projects it as
request-only human data, leaving the static system prompt independent of locale.
Clients without a supported locale retain message-language inference.

`AppConfig.lead_prompt_overlay` wraps the fully rendered lead system prompt with
literal operator prepend/append text. Do not template-format these extensions
or source them from run context. The graph and assembly descriptor must see the
same resulting prompt. Empty overlays preserve bytes.

Run admission clears caller and restored reply destinations. Only the explicit
authenticated interface marker or trusted chat origin adds a sentence to the
lead prompt. Other runs keep the original prompt.

Instance company tools require a host-admitted foreground run. Issue schemas from
current company grants and check the final tools, including middleware declarations,
against a separate grant read. Preserve product tool names and deferred selection.
The model receives connection names as transient data. Each call resolves its
current definition and commits a sending event before dispatch. An interrupted
call with only a sending event has an unknown outcome. Terminal inventory qualifies
the exact host-issued connection tool alongside its instance authority and
checkpoint-normalized connection inventory middleware. The terminal snapshot
witnesses rich tool messages and their artifacts. Inner MCP callbacks stay private.

**Lead Agent** (`packages/harness/deerflow/agents/lead_agent/agent.py`):
- `make_lead_agent(config: RunnableConfig)` is the published `langgraph.json`
  entry point; preserve its signature and bare-graph return type.
- Gateway `assemble_lead_agent(config, *, app_config=None)` returns
  `LeadAgentAssembly(graph, descriptor, effective_model, inventory_profile)`.
  `make_lead_agent` returns `.graph`; `runtime/runs/worker.py::_agent_graph` also
  accepts bare factories. `effective_model` stays available without observers.
  `assembly_descriptor.py::build_assembly_descriptor()` hashes effective model
  overrides, prompt, authorized tools and middleware order. The host-only
  `inventory_profile` binds actual normalized adapters without observer hashes;
  see [inventory](../../../../docs/RUN_OUTPUT_INVENTORY.md).
  The hashed skill catalog preserves `allowed_tools=None` (field omitted), `()`
  (declared empty), and non-empty allowlists as distinct compatibility-metadata
  states; allowlist ordering does not affect the fingerprint. The field is
  exported metadata only and never filters tools.
- Dynamic model selection via `create_chat_model()` with thinking/vision support
- Tools loaded via `get_available_tools()` - combines sandbox, built-in, MCP, community, and subagent tools
- Prompts: `apply_prompt_template()`; runtime scope: [guide](../agent_instances/AGENTS.md).
- Shell examples and file-delivery instructions follow the lead's authorized tools, including in the embedded client. A registered Bash subagent also needs the parent's shell grant.
- Custom Agent `memory_enabled: false` disables memory reads, writes, tools, and compaction flushes while retaining date context; manual compaction trusts the state-producing checkpoint's agent binding, and global disable stays authoritative. Embedded clients cache the named policy by agent/user until `reset_agent()`; unreadable configs keep the legacy enabled default and log a warning.
- **Prompt trust**: framework authority uses the system channel; user/model-influenced text uses the sanitized `HumanMessage` data channel. Never interpolate untrusted values into system text—even escaped tags do not neutralize natural-language injection (PR #5090). Register new framework block tags in `_BLOCKED_TAG_NAMES` and its literal sanitizer test cases.
- Pass the same rendered prompt and middleware objects to the graph and assembly descriptor so observers describe the live graph, including Custom Agent `allowed_subagents` scope.

**ThreadState** (`packages/harness/deerflow/agents/thread_state.py`):
- Extends `AgentState` with: `sandbox`, `thread_data`, `title`, `artifacts`, `todos`, `uploaded_files`, `viewed_images`, `goal`, `promoted`, `delegations`, `skill_context`, `summary_text`
- Uses custom reducers: `merge_artifacts` (deduplicate), `merge_viewed_images` (merge/clear), `merge_goal` (preserve the active goal across ordinary state updates unless the goal writer replaces it), `merge_promoted` (union deferred tools within one catalog/user turn; replace on scope change; hash-only tool updates inherit scope), `merge_delegations` (append task delegation entries, same (run,id,dispatch_message_id) wins, terminal status never downgraded, capped to the most recent entries), and `merge_skill_context` (dedupe active-skill references by path, keep the most recently read entries; entries store a name/path/description reference, not the SKILL.md body). `summary_text` is a LastValue channel updated by summarization and projected into model requests as durable context data instead of being stored as a `messages` item.
- Delta-mode `merge_message_writes` normalizes the current message state once,
  then folds normalized writes in order with message-ID position indexes and
  deferred tombstone compaction. It preserves public `add_messages` behavior,
  including duplicate IDs, replacement position, removal errors,
  `REMOVE_ALL_MESSAGES`, null-write errors, and missing-ID allocation order,
  without rescanning the accumulated state for every write. Keep this
  full-parity contract covered by differential tests: LangGraph's private
  `_messages_delta_reducer` is also linear, but intentionally omits some of
  those public `add_messages` semantics and cannot be substituted directly.

`config.configurable` runtime keys (thinking, model, plan mode, subagent limits):
[details](../../../../docs/harness-guidance-details.md#agent-runtime-configuration).

Direct `create_deerflow_agent(..., subagent_runtime=...)` callers own one started
`SubagentRuntime` per capacity boundary: [details](../../../../docs/harness-guidance-details.md#direct-subagent-runtime).

Work attempts use `autonomous` interaction mode, so `ask_clarification` is never
offered. `runtime_scope.py::ASSIGNMENT_QUESTION_RULE` directs `report_work` with
`action: request_input` before stopping with a question; prose alone is no blocker.

Named-agent MCP credentials use a host-pinned definition and SOUL for an admitted
ordinary custom-agent run. A typed employee instance keeps its own definition,
memory audience and management policy and never inherits that human credential
grant. Runtime capabilities never come from checkpoint or request copies.
Delegations identify their dispatch message as well as run and provider call ID,
so repeated provider IDs cannot merge different tasks or under-count the cap.

Embedded skill storage is scoped to the resolved user and configured container path. Managed instances use their authorized projection.
