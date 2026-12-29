### Reply captions (`answer_caption.py`)

ModelSwitchMiddleware omits failure notices from prompts and captions the
first eligible lead answer per run. Gateway joins llm.stand_in by run and
message IDs as additional_kwargs.model_line. Branch and continuation seeds
keep captions. Localize snapshot line and failure. For resend_of, recheck
input, sender, files and scope at admission. Key admission by thread and
notice ID so delayed requests on other workers cannot start another copy.

### MindIE XML tool arguments (`packages/harness/deerflow/models/mindie_provider.py`)

Parse XML tool calls from the original model response before applying escaped-newline
compatibility fixes to the remaining prose. Parse JSON and Python-literal arguments
from their original escapes. For non-JSON raw-string parameters, decode literal
`\n` outside fenced code and trim surrounding whitespace, retaining the gateway's
existing multiline-file/command behavior. Raw strings cannot distinguish intended
literal escapes from over-escaped newlines. Numeric failures and non-finite floats
in list/tuple/set items or dict keys/values preserve the entire argument. Keep the
existing content path when no tool calls can be parsed and preserve native tool
calls. This contract is shared by sync/async generation and tool-enabled simulated
streaming; no-tool native streaming has its own chunk handling. Coverage:
`tests/test_mindie_provider.py`.

### MindIE XML numeric arguments (`mindie_provider.py`)

The XML parser recognizes JSON numeric syntax, including signed, fractional,
and exponent values. Invalid numeric forms such as `007`, `3.`, and `+3` remain
strings. Numeric conversion failures preserve the entire argument, including
lists or objects with overflowing or underflowing floats or oversized integers.
Only JSON syntax errors may use the existing Python-literal fallback; never retry
numeric conversion failures through `ast.literal_eval`, which can silently turn
nested underflow into zero. Regression coverage is in `tests/test_mindie_provider.py`.

### Model Factory (`packages/harness/deerflow/models/factory.py`)

`selection.py` resolves direct user model controls against the visible catalog without model calls. `aliases` is presentation metadata, stripped from provider kwargs and assembly parameters. Gateway copies `subagent_model_name`/`model_selection_requested` into runtime context only. Explicit choices use `model:use` with no deny-to-default substitution; provider errors retain deployment policy. Bind selected child names through cloned task schemas; never mutate shared tools or agent configs.

Request-admission waits follow the next scheduled admission and configured
interval, capped at 50 ms; the cap must not become a minimum poll interval that
limits high-RPM throughput. Local `AdmissionError` is structurally non-retriable
in LLM error handling regardless of its message text. Immediate admission and
joining the blocking FIFO are one lock-protected decision: do not split the
fast-path permit check from queue insertion, or an older caller can be overtaken
while handing off to the wait queue.

`OpenAIEmptyChoicesMixin` translates HTTP-success responses with an empty
`choices` list into the shared `EmptyModelResponseError` before provider adapters
reach LangChain's list indexing. Keep it in every OpenAI-compatible adapter;
the factory maps legacy `langchain_openai:ChatOpenAI` profiles to
`GuardedChatOpenAI`. Regression coverage lives in `tests/test_openai_response_guard.py`
and `tests/test_model_factory.py`.

`OpenAIStreamTruncationMixin` tracks the last tool delta per stream. The
factory guards exact ChatOpenAI, AzureChatOpenAI and ChatDeepSeek classes
across import aliases. Keep sync and async stream closure, the selected SDK
client and DeepSeek usage accounting intact. A cut or unsuccessful tool
stream gets `stream_truncated` for the agent guard. If more tool data
follows a terminal signal or endings conflict, `stream_terminal_invalidated`
stops the whole run. On conflicting endings keep each finish reason or
Responses status and reason together in `stream_terminal_signals`. Run
configured safety detectors on these signals in detector order and audit
one match without arguments. Only a final, unambiguous cap can retain the
ordinary length or safety outcome. Match known finish reasons regardless of
case; an unknown one never confirms a call. A completed Responses reply needs no Chat Completions finish reason.
Keep finish reasons on null Chat deltas. Drop a repeat of the same Chat reason
before chunks merge: LangChain joins them and hides the cap. Match supplied completion IDs
and choice indices before conversion. An empty completion or call ID is not known yet. A Chat tool index refers to one
call for the whole stream. It may occur several times in a frame (see
"Streamed Chat tool fragments"). Only a single call that arrives whole may omit it. Null arguments throughout mean none. Each call needs a name and must
not carry a custom marker beside its function payload. Keep this state per stream. Check Responses envelopes on the
request-local SDK stream before conversion discards failure events or hides
a contradiction between the event type and payload. Match streamed function
arguments to the item and response snapshots before accepting success.
Check the actual converted tool indices and require complete argument
objects before dispatch. Never rely on the SDK repairing partial JSON. Keep
the argument data request-local and out of terminal metadata. Preserve both header
modes and keep concurrent calls independent. Test both APIs with bound tools.

#### Streamed Chat tool fragments (`tool_call_fragments.py`)

Do not reject a call for the way its text was split. OpenAI's schema allows an
index to repeat inside a frame, and some servers use that. LangChain's
`merge_lists` merges later frames into the opening one but leaves duplicates
within the opening frame unmerged, which loses arguments. `ToolCallFragments`
closes that gap: `_normalize_chat_chunk` merges by index ahead of the converter,
so everything downstream reads the same merged chunks and the guard checks
finished calls. An adapter with its own converter must run that method exactly
once per frame.

- The known ID repeated with the whole name so far says the name again. Any
  other name is a fragment, also a repeated name without the ID. If a fragment
  with the ID equals the name so far, it counts as said again.
- Keep only ID and name between frames. Do not rejoin arguments or hold a frame.
- `StreamRejection` names the first fault. The guard stores it under
  `stream_rejection_reason` and logs it once, beside the model and completion
  ID. Never add anything the model or a tool wrote to either place.

Coverage: `tests/test_tool_call_fragments.py`.

Both MiniMax wizard presets use `PatchedChatMiniMax`. Replay assistant
`reasoning_content` with the shared payload helpers after serialization.
Only extract a leading `<think>` block from a complete reply when MiniMax
sent no separate reasoning. Preserve literal tags in the body. The offline
wizard tests cover both regions through the model factory and SDK.

If advancing the provider iterator fails with unfinished tool data, emit the
same interruption marker as silent EOF. A transport, decoding or provider
failure here can otherwise retry the model or repeat earlier batch actions.
Keep the catch scoped to iterator advancement. A single confirmed provider
length or safety cap retains its normal outcome if the next read fails,
including on text-only replies. Consult the active safety detectors when
available and keep successful finishes out of this exception path.
Keep conflicting endings and later tool data
on the interruption path. Propagate cancellation, consumer failures, errors
without tool data or a known cap and errors after a successful finish.
Exercise the public SDK streams and the real subagent executor with both SQL
batch stores.

For GPT-6 sampling, check the Responses payload after LangChain resolves
tool bindings and reasoning. Use the selected sync or async SDK client's
address and the release catalog. Account for the SDK's top-level
`extra_body` overrides without editing caller data. Keep Chat Completions,
custom endpoints and disabled reasoning unchanged.

- `create_chat_model(name, thinking_enabled)` instantiates LLM from config via reflection
- Legacy disable-path heuristics treat null `extra_body`, `thinking`, and nested `extra_body.thinking` template values as absent, allowing native/vLLM fallbacks. The enable path still forwards configured values. Regression cases live in `tests/test_model_factory.py`.
- Supports `thinking_enabled` flag with per-model `when_thinking_enabled` / `when_thinking_disabled` overrides; on both the legacy and the contract path every template and every synthesized `extra_body` payload goes through `_merge_thinking_payload` (the native-Anthropic disable assigns the top-level `thinking` mapping outright — a tagged union keyed by `type`): keys are never removed (a template can only add or override; nested mappings inherit the profile's other keys), template wins on conflicts, so a template's `extra_body` never clobbers sibling keys such as `extra_body.tool_stream`. Corollary: a disable template cannot clear a key the profile sets, so enable-only keys such as `extra_body.thinking.budget_tokens` belong in `when_thinking_enabled`, never in the base `extra_body`. Templates are deep-copied as they are merged, so constructor kwargs never alias the cached `ModelConfig`. The vLLM switch has two spellings (`_VLLM_THINKING_SWITCHES`: legacy `thinking` alias, `enable_thinking`); when a profile spells it differently from the payload, the payload's value is mirrored onto the profile's spelling rather than deleting or canonicalizing it — `VllmChatModel` collapses the pair to `enable_thinking`, other OpenAI-compatible classes send both, and either way the server reads the template's intent. Do not canonicalize `thinking` → `enable_thinking` in the factory: chat templates differ on which key they honor, and only `VllmChatModel` opts into that remap
- Supports vLLM-style thinking toggles via `when_thinking_enabled.extra_body.chat_template_kwargs.enable_thinking` for Qwen reasoning models, while normalizing legacy `thinking` configs for backward compatibility
- A per-request `reasoning_effort` kwarg (the regular, non-bootstrap lead-agent build passes it even when `None`) is popped from `kwargs` and layered like `model_overrides`: a non-`None` value replaces the profile's, and the thinking transforms applied afterwards (`when_thinking_enabled`, `when_thinking_disabled`, the `extra_body.thinking` disable path) still decide the final value. Never let a key reach the constructor through both `kwargs` and the profile settings — Python raises `got multiple values for keyword argument` and the lead agent cannot be built for that model. Codex checks the requested level itself. Pinned by `tests/test_model_factory.py` and `tests/test_lead_agent_model_resolution.py`
- Supports `supports_vision` flag for image understanding models
- Config values starting with `$` resolved as environment variables
- Missing provider modules surface actionable install hints from reflection resolvers (for example `uv add langchain-google-genai`)
- Optional `models[].request_admission` attaches a process-shared `BaseRateLimiter` at the model factory. Identical explicit groups share one FIFO across model instances, threads and event loops; implicit groups use the configured model name. Each company key is paced by itself: the registry key adds `AppConfig.key_of(name)` and uses the row's name (`row_of`), so the provider's key keeps its budget and a key keeps its own whichever is asked first. Policies are immutable once registered and conflicting settings fail construction. A monotonic minimum interval spaces requests without idle-time burst credit; bounded waiters poll without occupying executor threads and unregister in `finally`. The factory strips the policy from provider kwargs and sets exposed SDK `max_retries=0` so middleware retries re-enter admission. This limits model invocations, not tokens or a distributed provider account; custom providers bypassing BaseChatModel hooks are outside the contract. Tests: `test_model_request_admission.py` and `test_model_request_admission_fifo_atomic.py`.
- `_apply_openai_responses_api_default` routes the gpt-6 family through the OpenAI Responses API by default (`use_responses_api: true` + `output_version: responses/v1`), because the locked `langchain-openai==1.2.1` lacks a gpt-6 routing branch and OpenAI rejects function tools for gpt-6 on `/v1/chat/completions`. Gated on `issubclass(model_class, BaseChatOpenAI)` and a `gpt-6`-prefixed `model`. An explicit `use_responses_api` always wins; custom endpoints (`base_url`/`openai_api_base` or a set `OPENAI_BASE_URL`/`OPENAI_API_BASE` environment variable) and `AzureChatOpenAI` are skipped (they may lack `/responses`); an explicit `output_version` alone is preserved while `use_responses_api: true` is still injected; injection is logged. Regression cases live in `tests/test_model_factory.py` (issue #6841).

### Reasoning Capability Contract (`packages/harness/deerflow/models/reasoning.py`)

Mapping-valued `ModelConfig.reasoning` (issue #5073) is an optional declarative contract beside
the legacy `supports_thinking` / `supports_reasoning_effort` booleans: thinking
`unsupported | optional | required`, `on_disable_request` (`keep_enabled` or
`reject`, required-thinking only), the payload `dialect` (`auto` infers it from
`when_thinking_enabled`), the reasoning `history` requirement, and an `effort`
vocabulary with `default`, generic-value `aliases`, and a serialization `path`.
A boolean or level-string `reasoning` (`true` / `false`, or `low|medium|high` for
gpt-oss style models) remains a native ChatOllama provider setting; the factory
forwards it on the legacy path, and the assembly descriptor keeps it — like a
declared contract's `dialect` / `history` — inside `model_parameters` so
request-affecting reasoning settings move the fingerprint. When the block is
present the booleans are derived from it and contradictory
profiles fail at config load (`required` + `when_thinking_disabled`, `unsupported`
+ an enable template, a `default` outside `values`, an explicit boolean that
disagrees, an effort value at `effort.path` in the profile or in the
`when_thinking_*` / `thinking` templates that the contract rejects, a `path` that
is not a dotted identifier or would overwrite a whole mapping, or a stale
`reasoning_effort` key beside a custom effort path). The factory strips a
generic effort key from runtime overrides for custom-path contracts. `default` also
governs callers that never choose an effort (summarization, title, subagents), so
shipped profiles keep it below the provider's deepest level.

`resolve_reasoning_contract` turns any profile (legacy or declared) into an
immutable `ReasoningContract`, `resolve_reasoning_request` applies a caller's
generic `thinking_enabled` / `reasoning_effort` to it, and
`reasoning_capabilities_payload` projects it for `/api/models` and
`DeerFlowClient` (`reasoning` object, `source: legacy|contract`).
`create_chat_model` is the single enforcement point for every caller (lead agent,
subagents, summarization, title, one-shot utilities): a required-thinking model
never enters the disable branch, effort is mapped through aliases or the default
and otherwise dropped, and `dialect` synthesizes the on/off payload when no
template exists. For a top-level effort contract, a disabled template that sets
`reasoning_effort: "none"` wins over explicit or default request effort. Legacy profiles (no mapping-valued `reasoning:` contract) keep the historical path
byte-for-byte, including the synthesized `reasoning_effort=minimal` on the
OpenAI-compatible disable path. The lead agent and the subagent descriptor resolve
the same policy first so run metadata reports the effective values. Design note:
`docs/plans/2026-09-23-reasoning-capability-contract.md`; tests:
`tests/test_reasoning_contract.py`, the contract section of
`tests/test_model_factory.py`, `tests/test_models_router_reasoning.py`.

### CLI credential files (`packages/harness/deerflow/models/credential_loader.py`)

CLI credential JSON uses `utf-8-sig` for locale-independent reads with optional
BOM. Decode failures follow the existing unreadable-source path, preserving
Claude's override-to-default fallback. Doctor's mirrored JSON reader must accept
the same optional BOM. Tests: `test_credential_file_encoding.py`.

### Codex tool-call/result serialization (`packages/harness/deerflow/models/openai_codex_provider.py`)

`_convert_messages` uses `_is_valid_call_id` for both assistant tool calls
(including `invalid_tool_calls`) and tool results, omitting empty or
whitespace-only call IDs even when direct provider use bypasses middleware repair.
Non-blank IDs remain byte-for-byte unchanged so calls and results keep their
correlation; serialization does not trim IDs or rewrite the input messages.
Each omitted tool result emits a warning with its normalized content length;
the warning never includes the result content.
Coverage: `tests/test_codex_provider.py`.

Codex function-tool conversion preserves explicit `strict=True` and `False`
for wrapped and flat dictionaries; missing or `None` stays omitted to preserve
the provider default. Wrapped dictionaries and converted `BaseTool` schemas
share `_convert_tools` so binding cannot discard the setting. Keep caller
schemas and definitions unchanged. Offline sync/async request and tool-followup
coverage: `tests/test_codex_tool_strict.py`.

Codex forwards `tool_choice` from `bind_tools` and direct sync/async calls.
Normalize `any`/`True` to `required`, named or wrapped function selections to
Responses' flat `{type: function, name: ...}` shape, and omit `None`/`False`.
Validate bound selections at `bind_tools`; validate invocation overrides again
before HTTP. `required` needs at least one converted function tool, and a named
selection must match a converted function. `auto` and `none` remain valid without
tools. Per-call choices override bound choices without mutating caller definitions
or history. Offline HTTP serialization and tool-followup coverage:
`tests/test_codex_tool_choice.py`.

### Codex SSE termination (`packages/harness/deerflow/models/openai_codex_provider.py`)

Completed responses with null, omitted, or empty `usage` retain their text,
reasoning, and tool calls. Normalize unavailable usage to the existing empty
mapping fallback while keeping `AIMessage.usage_metadata` as `None`; populated
usage mappings, including zero counts and cached/reasoning token details, remain
unchanged.

`response.completed` ends stream consumption immediately, before transport EOF;
retain the output-item recovery path for empty completed output. Terminal
`response.failed`, `response.incomplete`, and `error` events raise with their
error code/message or incomplete reason, closing the response and client without
returning partial output. Non-object error details or response containers are
reported as text instead of raising `AttributeError`. SSE failures do not enter
the HTTP-status retry loop.
Offline HTTP-stream coverage: `tests/test_codex_stream_terminal_events.py`.

### Codex Retry Delays (`openai_codex_provider.py`)

Prefer numeric `retry-after-ms` over numeric or HTTP-date `Retry-After` hints.
Interpret HTTP-date values in UTC, including the obsolete timezone-less asctime
form. Apply `utils.retry_after.bounded_retry_after_ms` to every parsed delay:
past dates retry immediately; malformed, non-finite or over-24-hour hints retain
local exponential backoff. Keep millisecond hints numeric-only. Offline coverage
in `tests/test_codex_retry_after.py` includes public sync/async HTTP retries.

### Claude Code Credentials (`packages/harness/deerflow/models/credential_loader.py`)

- `ClaudeChatModel.model_post_init` calls `load_claude_code_credential()` when a CLI-backed instance lacks a usable key, and `create_chat_model` builds fresh instances per run (lead agent, title, summarization, subagents)
- `$CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` is a one-shot handoff: a pipe returns EOF and a file keeps its advanced offset. `_read_secret_from_file_descriptor` therefore caches a non-empty secret per `(env_var, fd)` under a lock held across the read. Do not drop the cache or the lock — later instances would get no credential, and the Anthropic SDK raises `TypeError: Could not resolve authentication method` before sending. Empty reads, `OSError`, and UTF-8 decode failures are not cached; unreadable handoffs return `None` so the loader can try credential files. Warnings must not include token contents. The key is the descriptor number on purpose — a closed handoff keeps serving its token, and a secret placed on a recycled number in-process is not re-read unless the cache is cleared. The cache is per process, so a new process (e.g. a uvicorn `--reload` worker) cannot recover a drained descriptor. Pinned by `tests/test_credential_loader.py` and `tests/test_claude_fd_encoding.py`, including two-instance `ClaudeChatModel` tests

### Claude Retry Delays (`claude_provider.py`)

`_calc_backoff_ms` uses `utils.retry_after.bounded_retry_after_ms` for integer-second
provider hints and HTTP-date hints (including obsolete forms interpreted in UTC).
Invalid or over-24-hour values retain local exponential backoff; finite negative
values and past dates clamp to zero. Sync/async 429/500 regressions live in
`tests/test_claude_provider_retry_after.py`; `tests/test_claude_retry_after_dates.py`
exercises public invocation through real SDK clients with offline HTTP transports.

### Provider Retry Admission (`claude_provider.py`, `openai_codex_provider.py`)

With DeerFlow `RequestAdmission`, `ClaudeChatModel` and `CodexChatModel` disable their own retry loops
(`retry_max_attempts=1`) even when config/caller kwargs request more attempts.
Log a warning with the previous attempt count when reducing a value above one;
already-single-attempt models should not warn.
The factory also disables SDK retries; middleware retries re-enter admission.
Unpaced models and unrelated custom rate limiters keep their wrapper retry policy.
`tests/test_model_request_admission.py` covers public sync/async calls through offline HTTP transports.

### Claude Prompt Caching (`packages/harness/deerflow/models/claude_provider.py`)

- The Anthropic API-key wizard, YAML example, catalog and saved presets use
  `ApiKeyClaudeChatModel`. Preserve their configured model, thinking templates,
  sampling and SDK retry settings. Key-only clients require an explicit key
  and suppress the SDK's independently loaded bearer token in sync and async
  requests. Limit automatic cache marks to the bundled native preset at its
  own address. Keep the Claude Code OAuth setup on `ClaudeChatModel`.
- The request payload shares objects with the caller: langchain-anthropic forwards Claude-native blocks (an image or document with a `source`, search results) and list-form system blocks by reference, and a reused tool binding passes its own tool dicts (the lead agent re-binds per call, so its tool dicts are fresh). Writing `cache_control` in place checkpointed the markers with the thread's messages, and the stale ones pushed every later request past the 4-breakpoint limit
- Every request goes through `_strip_cache_control`, with caching on or off, so markers stored by older checkpoints never reach the API. It copies a marked block without its marker and replaces the system, message, content and tool lists and every message dict with copies; langchain-anthropic already builds fresh message dicts and content lists, so that part is defensive
- `_apply_prompt_caching` must call `_strip_cache_control` first: it then replaces slots in those payload-owned lists with marked copies and writes `msg["content"]` on copied message dicts, placing at most four breakpoints. Pinned by `tests/test_claude_provider_prompt_caching.py`
- Exclude `thinking` and `redacted_thinking` blocks before selecting the last four cache candidates: Anthropic forbids direct `cache_control` on these blocks. Keep their content, signatures/data and order intact so they remain part of the prefix covered by a later eligible breakpoint. Stripping stale markers must not add them back to thinking blocks or mutate caller-owned history. The same suite exercises real sync/async SDK tool-followup requests through offline transports.

### Earlier Claude Thinking (`preserved_thinking.py`)

- `preserved_thinking.py` asks Anthropic, for one request, to skip saved thinking whose beginning changed; `utils/thinking.py` takes thinking out of the saved messages for good, for every provider ([rules](../utils/AGENTS.md#removed-thinking-thinkingpy)).
- Newer Claude models refuse a request when the system prompt, tools or messages before a kept thinking block changed. We change them on purpose (compaction, durable context, project, date and language notes, tools), so `PreservedThinking`, directly above `ChatAnthropic` in every Claude client, sets `thinking.block_binding.prefix_mismatch_behavior: "drop_block"` with its beta on requests that carry earlier thinking.
- With thinking off, or at an address not known to take the beta, the request carries no earlier thinking; tool calls stay. An operator's own `prefix_mismatch_behavior` wins; the beta in the operator's `betas` marks an address as taking it.
- `config/claude_thinking_checks.py` lists the documented models on both sides and the hosts that take the beta. Names are read as family and version in either order. Any other `claude-` name is taken to check; without a configured `thinking` its earlier thinking is left out, since adding `adaptive` could be refused or turn thinking on. Add a new model to its side when it is released. Keep the lists as constants: the module is first imported while a model is built, which can be on the event loop, where a file read raises and drops a company key.
- When `thinking` is unset the setting goes through `extra_body`, so LangChain still streams tool-less answers as text.
- Change only the request, by replacing payload values: they alias client settings and thread messages. Requests to other models stay as they were. Coverage: `tests/test_claude_earlier_thinking.py`.

### Claude Thinking Budget (`packages/harness/deerflow/models/claude_provider.py`)

- With `auto_thinking_budget=True`, manual `thinking.type=enabled` requests validate integer budgets of at least 1024. Ordinary thinking also requires `budget_tokens < max_tokens` and integer `max_tokens > 1024`; an absent/null budget uses `max(1024, int(max_tokens * 0.8))`, defaulting to an 8192 output limit.
- Manual interleaving permits a budget equal to or above a positive integer output limit, but only with tools, the effective `interleaved-thinking-2025-05-14` beta, and a supported Sonnet 4/4.5/4.6 or Opus 4/4.1/4.5 model (aliases and dated IDs). Haiku 4.5 and Opus 4.6 do not interleave in manual mode even with that header. Follow [Anthropic's model-specific rules](https://platform.claude.com/docs/en/build-with-claude/extended-thinking#interleaved-thinking-in-manual-mode) when updating this capability gate.
- Resolve the beta header as the SDK does: client defaults, then request `betas` (including an empty list), then `extra_headers`. Match comma-separated beta names exactly; a removed or replaced beta must not relax the budget bound.
- Automatic allocation replaces the payload's thinking mapping with a copy: LangChain aliases it to `self.thinking`, so in-place writes leak across requests and make smaller per-call output limits fail. `auto_thinking_budget=False` bypasses normalization/validation; absent, disabled and adaptive thinking remain untouched. Coverage: `tests/test_claude_provider_thinking.py`, including native request construction and offline SDK serialization.

### DeepSeek streaming usage

`PatchedChatDeepSeek` subtracts previously reported counters inside chunk
conversion, after restoring Moonshot's cache-write detail. Keep usage state on
each sync or async iterator and bind it only while advancing the parent before
callbacks. Restore the context before yielding so interleaved calls and reused
provider IDs stay independent. Sparse cache details retain their last reported
counts. Coverage: `tests/test_patched_deepseek_stream_usage.py`.

### vLLM Provider (`packages/harness/deerflow/models/vllm_provider.py`)

- `VllmChatModel` subclasses `langchain_openai:ChatOpenAI` for vLLM 0.19.0 OpenAI-compatible endpoints
- Preserves vLLM's non-standard assistant `reasoning` field on full responses, streaming deltas, and follow-up tool-call turns, falling back to the legacy `reasoning_content` wire field when `reasoning` is absent or null (a payload carrying both keeps `reasoning`); `_pick_reasoning` owns this precedence across all three paths and preserves empty-string `reasoning` rather than falling back
- Designed for configs that enable thinking through `extra_body.chat_template_kwargs.enable_thinking` on vLLM 0.19.0 Qwen reasoning models, while accepting the older `thinking` alias
- Normalize the legacy thinking alias on a request-owned `extra_body` copy. Never modify model defaults or caller-owned mappings: a reused request must be able to switch `thinking` off without inheriting a synthesized `enable_thinking=True`. Preserve explicit canonical-key precedence and unrelated fields. Coverage: `tests/test_vllm_provider.py`.
- `cumulative_stream_usage` is an opt-in model setting (default `false`) for endpoints that repeat cumulative token totals on each streaming chunk. The provider converts snapshots to deltas only when a stable completion id is present, isolates interleaved streams by id, and leaves the original usage untouched otherwise. Per-model tracking is lock-protected and cleared on the trailing empty-`choices` frame whether or not that frame carries usage. A soft cap of 1024 ids evicts only entries idle for at least one hour; active streams may temporarily exceed the cap so eviction cannot corrupt their deltas. Regression coverage lives in `tests/test_vllm_provider.py`.

### MindIE Provider (`packages/harness/deerflow/models/mindie_provider.py`)

Public sync and async streams use the same message normalization. No-tool native
streams share the fence-stateful newline decoder; tool-enabled streams explicitly
request `stream=False`, including with `streaming=True` model defaults, then use
the shared simulated chunker. Preserve terminal usage exactly once, XML/native
tool calls, invalid calls, and the original messages. Offline SDK boundary tests:
`tests/test_mindie_provider.py::test_public_stream_compatibility_through_sdk`.

Whole-response and streaming newline decoding protect both triple-backtick and
triple-tilde fences. The earliest opener wins, only the same delimiter closes it,
and an unclosed fence keeps the remainder verbatim. Boundary and mixed-delimiter
regressions live in `tests/test_mindie_newline_fences.py`.

`_fix_messages` converts tool results to the XML text format expected by MindIE.
Only tool-message `type=json` payloads join the text channel; other non-text
blocks remain omitted. Keep the `<tool_response>` escaping boundary and the
non-serializable/circular JSON fallback. Output limits belong to
`ToolOutputBudgetMiddleware`, including mixed JSON/media results and configured
exemptions. Enabled PII redaction scans JSON keys and values before serialization.
Regression coverage: `test_mindie_provider.py`, `test_pii_redaction_middleware.py`,
and `test_tool_output_budget_middleware.py` in `tests/`.

### Managed shared models (`config/managed_models.py`)

`ManagedModelStore` persists a Fernet-encrypted catalog plus its generated local key
under `runtime_home()/managed-models`. Files are atomically replaced with temporary
file permissions; complete read/modify/write transactions hold the process lock and
cross-process sidecar lock. Missing keys and invalid catalogs fail closed. Backups
and shared deployments must include both files. SQL storage does not replicate this
catalog. Admin-supplied endpoints can address local providers; only trusted admins
may create or probe them. On a tenant-written deployment
(`community/endpoint_policy.py`) a custom model carries `endpoint_policy: public`
(set in `runtime_config()`, never checked in a field validator: stored models
are read back through those) and `create_chat_model` hands it
`mcp/personal_network.py::public_endpoint_model_clients`, or refuses to build
it; an operator profile that sets the field is treated the same. There the
build error of any model is a fixed sentence, with type and failing fields
logged. Tests: `tests/test_custom_model_endpoints.py`.

`get_app_config()` and `reload_app_config()` merge enabled managed models after YAML
profiles, with YAML names winning conflicts, and then lay the company's keys over
the result (`config/company_keys.py`; see `config/AGENTS.md`). `resolve_model_fallbacks`
authorises a stand-in by its row (`AppConfig.row_of`), never by a key's own entry. A cached effective snapshot uses the
base config identity and content signatures of both files. Never mutate a previously
returned AppConfig: runtime-scoped and explicitly injected configurations remain
authoritative. `_managed_model_names` is private source metadata, not provider kwargs.
Direct `AppConfig.from_file()` continues to read only operator configuration.

A saved model's provider label, address, adapter, key field, listing and
defaults come from its entry in `config/model_providers/`; `config/saved_model_kinds.json`
adds what the saving release knew (the offered kinds, exact model IDs, fields
never sent, the check's forced tool). Any other ID, one an entry learned later
included, has an unsupported-thinking contract, no vision and no inferred context window. Verified DeepSeek presets declare an effort vocabulary of `low`/`medium`/`high`/`max`/`xhigh` (default `low`) and alias the generic `minimal` preset onto `low`, so a saved per-agent `minimal` default serializes as a value the official endpoint accepts (issue #4514).
Preset drafts cannot supply endpoints or adapter paths. Legacy custom
`openai-compatible` records retain endpoint-based official DeepSeek detection
(the data's `own_addresses`);
never infer that adapter from a model-name substring. Reads do not migrate the
catalog. New names are allocated under the existing catalog lock with bounded
ASCII slugs and random suffixes; edits preserve names and references.

Moonshot's two exact K3.1 Pro IDs use required thinking, `dialect=none`, preserved
history and native `low/high/max` effort (default `max`, no aliases). The shared
DeepSeek adapter gates final request normalization on the address of the
release's entry that lists the effective request model, including an `extra_body.model` override.
Omit the unsupported `thinking` switch and fixed sampling keys at both payload
levels without mutating caller mappings; the SDK merges `extra_body` last.
Keep K2.5, unknown IDs and other endpoints unchanged. Offline SDK coverage:
`tests/test_managed_moonshot.py`; live acceptance is a separate validation.

The admin-only `/api/managed-models/providers` exposes form metadata, not routing.
Full updates require the current revision. Omitted keys are retained only for
an unchanged provider/custom endpoint, an empty string clears the key and password
masks are rejected. Presets must have a key while enabled; disable before clearing.
Responses return `has_api_key`, never credentials, and request validation must
not echo sensitive input dictionaries. Keep the existing storage/lock/signature
mechanisms rather than adding a key store or writing YAML.

The Gateway probe uses `create_chat_model` with a fresh explicit AppConfig,
tracing off, bounded timeout/output and retries disabled. It uses the same
provider settings/reasoning transforms as chat. Disable optional thinking for
short probes; required thinking and unknown third-party models use automatic
tool choice. MiniMax's existing adapter normalizes the OpenAI SDK's
`max_completion_tokens` into MiniMax's documented `max_tokens` for both paths.
The `stepfun` preset reuses `PatchedChatStepFun` for reasoning capture/replay and
the same token-field normalization; its ordinary API route is distinct from Step Plan.
Tests: `test_managed_models.py`, `test_managed_deepseek.py`,
`test_managed_provider_presets.py` (real vendor SDKs with HTTP doubles), opt-in
`test_managed_deepseek_live.py` / `test_managed_presets_live.py`, and
`tests/blocking_io/test_managed_models.py`.

### A model not offered

- Admission (`app/gateway/services.py::_admit_model_choice`) refuses a start
  only with `409 {"code": "no_model"}` when `AppConfig.rows()` is empty, or
  `400 {"code": "not_offered"}` when `context.model_selection_requested` names
  a model not offered. A plain `model_name` switched off or gone is admitted;
  a key's own entry, an over-long name or control characters keep the 400.
- The lead agent answers such a run with the default in force at its start (a
  custom agent's own model in its chats; for a role denied the default, the
  first row it may use). `ModelSwitchMiddleware.not_offered` makes every
  answer carry an `llm.stand_in` event with `not_offered: true` and
  `reason: no_longer_offered`. The `asked` field uses the row's display
  name if present. For a retired name the Gateway looks up the most recent
  label used in a reply, leaving it null if there is no match.
- Subagents inherit the parent model if their selection becomes unavailable
  (`subagents/config.py::subagent_model_choice`); the executor keeps that in
  `RunFindings.stand_ins`, with no event.
- Configured system models go through `offered_or_default`. `/api/models`,
  suggestions and manual compaction use the reader's own default
  (`app/gateway/authz.py::reader_default_model`).
- When saving agents or managed subagents, validate availability only
  when the selection changes.

Tests: `test_model_not_offered*.py`, `test_subagent_model_not_offered.py`,
`test_agent_model_not_offered.py`.

### Recording which models ran

`ModelSwitchMiddleware` identifies the selected entry on each attempt.
`CALLED_ROW` feeds the journal and subagent usage reports. Keep the existing
per-SDK counts separate from the row totals. `RunFindings` tracks the
initial choice, substitutions, and up to 256 successful responses across
the lead and its subagents.

At completion, `RunRepository` writes the public summary in
`runs.model_record` and the restricted routing facts in
`run_model_answers` within the terminal update transaction. Run deletion
also removes those details. `thread_runs._run_responses` fetches routing
facts for admin sessions only. Never include any credential or credential
reference. Runs without a recorded choice keep a null summary.

### Provider request and cancellation compatibility

Claude OAuth betas precede both request betas and an `anthropic-beta` header;
copy caller lists/dicts before merging them so request overrides cannot erase
`oauth-2025-04-20` or mutate another request. Codex async generation owns its
HTTPX stream; offload trust loading, keep retry sleeps cancellable and drain
client close across repeated cancellation. Regressions use offline serialization
and real loopback EOF. Replayed vLLM reasoning remains token-countable while
staying outside summarization input.

Model deployments in the same explicit quota group share rate-limit cooldowns. Keep native DeepSeek cache-hit usage when the provider also emits a generic usage envelope.

Provider rate-limit retry hints use bounded, finite values and retain native provider error handling.
