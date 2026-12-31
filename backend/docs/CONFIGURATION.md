# Configuration Guide

This guide explains how to configure DeerFlow for your environment.

## Personal memory storage

With SQLite or PostgreSQL, DeerMem stores facts in the application database.
Built-in `storage_class` values (`file`, `markdown` or empty) and
`retrieval_adapter` values (`fts5` or empty) select this behavior together.
The names still describe how files are handled where file storage applies.
An installation with custom adapters retains its own storage path. Reserve
up to five additional PostgreSQL connections per process using personal memory.

Read the [upgrade steps](../../docs/guide/memory.md#upgrading-to-database-storage)
before starting the new Gateway. An explicit `memory.backend_config.max_facts`
continues to apply. Omit it for 5,000 facts per database memory or 100 per
file memory. Remove older explicit `guaranteed_categories` and
`guaranteed_token_budget` values to use the database defaults of corrections
and preferences sharing 800 tokens.

## Prompt overlays

Operators can add instructions around existing system prompts in `config.yaml`.
Empty or omitted extensions preserve the original prompt exactly. The built-in
instructions remain present; extensions do not change tool authorization,
memory admission gates, or runtime limits.

```yaml
lead_prompt_overlay:
  prepend: "Use our organization's terminology in reports."
  append: "Conclude with decisions and unresolved questions."
subagents:
  agents:
    general-purpose:
      prompt_overlay:
        append: "Include evidence for research claims."
    bash:
      prompt_overlay:
        prepend: "Prefer reproducible, non-interactive commands."
memory:
  backend_config:
    prompt_prepend: "Prefer concise summaries of lasting preferences."
    prompt_append: "Preserve explicit corrections without redundant wording."
```

Merge these into existing sections rather than duplicating YAML keys. Extensions
are joined with two newlines around the assembled system text. They are literal:
`{conversation}` and JSON braces are not interpolated. The configuration loader's
existing `$ENV_VAR` resolution still applies to values beginning with `$`.
Use YAML block scalars for multiline instructions.

These are trusted operator instructions, never request/body context or per-user
agent data. Lead extensions apply to the assembled default or custom lead agent;
its SOUL, skills and runtime guidance remain intact. Subagent extensions also
support configured custom subagents and never mutate the shared built-in
registry. Explicit application snapshots remain isolated; subsequent assemblies
use new settings, while already-built graphs retain their prompt.

DeerMem's `memory_update` prompt extracts facts. File-backed memories also
update summaries. The historical `FACT_EXTRACTION_PROMPT` constant is not a
separate live extraction call. Its extensions wrap the first system message
after template rendering, leaving memory and conversation data in their original
human message. They also work with `prompts_dir` templates, which must include
a system message when overlays are used. Restart the memory backend/Gateway after
changing its configuration. Other memory backends do not consume these
DeerMem-specific fields. Existing external memory templates remain the mechanism
for complete template replacement; this feature adds no editing endpoint or UI.

## DeepSeek cache accounting

Models configured with `langchain_deepseek:ChatDeepSeek` or
`deerflow.models.patched_deepseek:PatchedChatDeepSeek` retain DeepSeek's native
`usage.prompt_cache_hit_tokens` as `input_token_details.cache_read` when the
standard `prompt_tokens_details.cached_tokens` field is absent or null. An
explicit standard count, including zero, takes precedence. Invalid native
counts are ignored; they do not fail an otherwise successful response.

This applies to synchronous, asynchronous and streaming calls. The existing
lead-agent journal and subagent usage handoff retain that count for per-model
cache-aware cost estimates. Cached tokens are a subset of input tokens, so
normalization never adds them or `prompt_cache_miss_tokens` to the input total.
Responses that already supply the standard field are unchanged. These are
provider-reported usage estimates, not a measurement of money saved by DeerFlow.

## Model request admission

For request-per-minute limits, opt into pacing on each relevant `models[]`
entry. For example, add this alongside its `name`, `use`, and `model` fields:

```yaml
request_admission:
  requests_per_minute: 60
  group: shared-provider-account
  max_wait_seconds: 300
  max_queue_size: 256
```

Like every other field, these accept `$VAR` environment references; an integer
field such as `requests_per_minute: $RPM` validates when the variable holds a
decimal integer.

Calls wait in a bounded FIFO before dispatch. At 60 RPM, admissions are spaced
at least one second apart, even after idle periods. The first call can proceed
immediately. Async waiting is cancellable; a cancelled or expired waiter spends
no admission. Queue overflow and wait expiry fail locally before dispatch.
The deadline covers admission waiting only, not the provider's response time.

An explicit `group` shares the budget across model profiles using the same
provider quota. Omit it for a separate budget per configured model name.
A company model key at the model's own provider (see
[Company model keys](#company-model-keys)) is paced by the same settings with a
budget of its own, in that group or under that name; a key at another provider
is not paced by them.
All profiles in a group must have identical settings. The limiter is shared by
factory-created model instances across threads and event loops, including
lead agents, subagents and auxiliary models using the standard LangChain
BaseChatModel invoke/stream hooks. Restart the Gateway after changing,
disabling or regrouping active policies; conflicting settings fail model
construction instead of resetting a live budget.

When Agent middleware receives HTTP 429 with a valid `Retry-After` (seconds or
HTTP date) or `retry-after-ms` of up to 24 hours, new requests in that admission
group also wait for the provider's cooldown, even if the failed call has no
retries left. A shorter subsequent hint cannot shorten the pause. Already
dispatched calls and independent groups are unaffected. Queue bounds, FIFO,
cancellation and `max_wait_seconds` still apply, so a waiting call can time out
before the cooldown ends. Missing or invalid hints and other statuses do not
pause peers. Calls outside Agent middleware do not publish cooldown feedback.

When enabled, exposed SDK `max_retries` settings are set to zero: SDK retries
would bypass the admission hook. Claude and Codex also set their provider-internal
`retry_max_attempts` to one, regardless of config or caller overrides, and log a
warning when reducing a larger value. Agent middleware retries still work,
including HTTP 529 overloads, and each new attempt is paced. Calls outside that
middleware no longer get SDK or Claude/Codex wrapper retries.
Custom providers that bypass BaseChatModel admission hooks or perform hidden
retries need their own integration. A caller-supplied `rate_limiter` cannot be
combined with `request_admission`.

This is **process-local RPM pacing**, not TPM accounting or a distributed quota
service. Divide the provider allowance among Gateway workers/replicas and allow
headroom for other applications. Provider token limits, external consumption,
billing failures and permanent errors can still fail a task. Existing
`llm_call.max_concurrent_calls` remains independent: when enabled, its slot is
held while the underlying model waits for admission, so use shared groups and
concurrency settings deliberately. Waiting contributes to model-call latency
and remains subject to the enclosing run's timeout. This option is off by
default and does not promise unlimited retries or eventual task completion.

## Config Versioning

`config.example.yaml` contains a `config_version` field that tracks schema changes. When the example version is higher than your local `config.yaml`, the application emits a startup warning:

```
WARNING - Your config.yaml (version 0) is outdated — the latest version is 1.
Run `make config-upgrade` to merge new fields into your config. This command uses the installed backend environment without resolving dependencies. On a fresh checkout, including a Docker-only host, run `(cd backend && uv sync --locked)` first.
```

- **Missing `config_version`** in your config is treated as version 0.
- Run `make config-upgrade` to auto-merge missing fields (your existing values are preserved, a `.bak` backup is created). It upgrades the file the Gateway loads, resolved as in [Configuration Priority](#configuration-priority).
- When changing the config schema, bump `config_version` in `config.example.yaml`.

## Configuration Sections

### Extensions

MCP servers and skill enabled states live in `extensions_config.json`, separate
from `config.yaml`. Use `mcpServers.<server>.routing` to add soft MCP tool
preference hints for requests that should prefer a specific MCP server or tool.
See [MCP Server Configuration](MCP_SERVER.md#routing-hints) for the schema,
example, and soft-vs-hard routing boundary.

Runtime edits to `extensions_config.json` (the MCP and skills APIs, the web UI,
`DeerFlowClient`, or an editor) are picked up by every Gateway process that reads
the same file: the process cache revalidates the file's path and content
signature on each read, so uvicorn workers and multi-instance Pods sharing one
volume converge without a restart or a per-Pod reload call. A change made through
an API call on one instance is visible to the others on their next request. A
missing, partially written or invalid file keeps the previously loaded configuration
until a complete revision lands, including when it disappears during a reload;
the Gateway logs one warning per such revision.

### Recursion Limits

Gateway runs use the top-level `recursion_limit` as their LangGraph super-step
budget when the request does not include an explicit value. It defaults to
`100`; raise it for deployments whose normal tasks need longer agent loops.
Valid request values take precedence, while invalid values fall back to the
configured default. `max_recursion_limit` (default `1000`) caps both sources to
limit runaway LLM cost. Both settings are read per run, so changes apply to the
next request without a Gateway restart.

A run that reaches its limit ends with status `error` and
`stop_reason: recursion_capped`. Its error message lists up to five outputs it
created but did not present and asks the user to send a message to continue.
An active goal stands down without an evaluator call and stays active.

These settings also apply to IM channel runs. A `recursion_limit` in an IM
channel's `session.config` (for all channels, one channel or one user) takes
precedence. The GitHub channel instead uses `250`, or a higher
`session.config` value, unless the agent sets `github.recursion_limit`.
Embedded `DeerFlowClient` runs retain their own defaults and per-call options.

### Models

Configure the LLM models available to the agent:

```yaml
models:
  - name: gpt-4                    # Internal identifier
    display_name: GPT-4            # Human-readable name
    use: langchain_openai:ChatOpenAI  # LangChain class path
    model: gpt-4                   # Model identifier for API
    api_key: $OPENAI_API_KEY       # API key (use env var)
    max_tokens: 4096               # Max tokens per request
    temperature: 0.7               # Sampling temperature
```

**Supported Providers**:
- OpenAI (`langchain_openai:ChatOpenAI`)
- Anthropic (`deerflow.models.claude_provider:ApiKeyClaudeChatModel`) uses the configured `api_key`, enables prompt caching and leaves retries to the SDK.
- DeepSeek (`langchain_deepseek:ChatDeepSeek`)
- Xiaomi MiMo (`deerflow.models.patched_mimo:PatchedChatMiMo`)
- Claude Code OAuth (`deerflow.models.claude_provider:ClaudeChatModel`)
- Codex CLI (`deerflow.models.openai_codex_provider:CodexChatModel`)
- Any LangChain-compatible provider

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

**Auth behavior for CLI-backed providers**:
- `CodexChatModel` loads Codex CLI auth from `~/.codex/auth.json`
- The Codex Responses endpoint currently rejects `max_tokens` and `max_output_tokens`, so `CodexChatModel` does not expose a request-level token cap
- `ClaudeChatModel` accepts `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`, `CLAUDE_CODE_CREDENTIALS_PATH`, or plaintext `~/.claude/.credentials.json`
- A `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` handoff is drained on first use and the token is kept for the life of the process, so every `ClaudeChatModel` instance reuses it
- On macOS, DeerFlow does not probe Keychain automatically. Use `scripts/export_claude_code_oauth.py` to export Claude Code auth explicitly when needed

To use OpenAI's `/v1/responses` endpoint with LangChain, keep using `langchain_openai:ChatOpenAI` and set:

```yaml
models:
  - name: gpt-5-responses
    display_name: GPT-5 (Responses API)
    use: langchain_openai:ChatOpenAI
    model: gpt-5
    api_key: $OPENAI_API_KEY
    use_responses_api: true
    output_version: responses/v1
```

For OpenAI-compatible gateways (for example Novita or OpenRouter), keep using `langchain_openai:ChatOpenAI` and set `base_url`:

> **Note:** for `langchain_openai:ChatOpenAI` the endpoint override key is `base_url` (not `api_base`). If you write `api_base` it is automatically normalized to `base_url`, and unrecognized keys are logged with a warning at model-build time. Some other model classes (e.g. `PatchedChatDeepSeek`) do use `api_base` — match the key to the class you configured.

```yaml
models:
  - name: novita-deepseek-v3.2
    display_name: Novita DeepSeek V3.2
    use: langchain_openai:ChatOpenAI
    model: deepseek/deepseek-v3.2
    api_key: $NOVITA_API_KEY
    base_url: https://api.novita.ai/openai
    supports_thinking: true
    when_thinking_enabled:
      extra_body:
        thinking:
          type: enabled

  - name: minimax-m3
    display_name: MiniMax M3
    use: deerflow.models.patched_minimax:PatchedChatMiniMax
    model: MiniMax-M3
    api_key: $MINIMAX_API_KEY
    base_url: https://api.minimax.io/v1
    max_tokens: 4096
    temperature: 1.0  # MiniMax requires temperature in (0.0, 1.0]
    supports_vision: true

  - name: minimax-m3.1-flash
    display_name: MiniMax M3.1 Flash
    use: deerflow.models.patched_minimax:PatchedChatMiniMax
    model: MiniMax-M3.1-Flash
    api_key: $MINIMAX_API_KEY
    base_url: https://api.minimax.io/v1
    max_tokens: 4096
    temperature: 1.0  # MiniMax requires temperature in (0.0, 1.0]
    supports_vision: true  # Thinking is always on (like M2.7); thinking.type=disabled is rejected

  - name: minimax-m2.7
    display_name: MiniMax M2.7
    use: deerflow.models.patched_minimax:PatchedChatMiniMax
    model: MiniMax-M2.7
    api_key: $MINIMAX_API_KEY
    base_url: https://api.minimax.io/v1
    max_tokens: 4096
    temperature: 1.0  # MiniMax requires temperature in (0.0, 1.0]
    supports_vision: false  # M2.7 is text-only; M3 supports vision

  - name: minimax-m2.7-highspeed
    display_name: MiniMax M2.7 Highspeed
    use: deerflow.models.patched_minimax:PatchedChatMiniMax
    model: MiniMax-M2.7-highspeed
    api_key: $MINIMAX_API_KEY
    base_url: https://api.minimax.io/v1
    max_tokens: 4096
    temperature: 1.0  # MiniMax requires temperature in (0.0, 1.0]
    supports_vision: false  # M2.7 is text-only; M3 supports vision
  - name: openrouter-gemini-2.5-flash
    display_name: Gemini 2.5 Flash (OpenRouter)
    use: langchain_openai:ChatOpenAI
    model: google/gemini-2.5-flash-preview
    api_key: $OPENAI_API_KEY
    base_url: https://openrouter.ai/api/v1

  - name: nvidia-nemotron-3.5-super-vl
    display_name: Nemotron 3.5 Super VL 120B (NVIDIA NIM)
    use: langchain_openai:ChatOpenAI
    model: nvidia/nemotron-3.5-super-vl-120b-a12b
    api_key: $NVIDIA_API_KEY
    base_url: https://integrate.api.nvidia.com/v1
    supports_vision: true
```

If your OpenRouter key lives in a different environment variable name, point `api_key` at that variable explicitly (for example `api_key: $OPENROUTER_API_KEY`).

**Thinking Models**:
Some models support "thinking" mode for complex reasoning:

```yaml
models:
  - name: deepseek-v3
    supports_thinking: true
    when_thinking_enabled:
      extra_body:
        thinking:
          type: enabled
```

#### Models registered through the Web

Models are no longer saved this way. At its first start with the wrapping
secret, the Gateway moves the saved models into the company model keys (see
[Keys and models saved by an earlier release](#keys-and-models-saved-by-an-earlier-release)):
a model whose provider the catalogue no longer describes, or that this release
cannot build, stays in the saved-models file, and a disabled preset model saved
with no key is dropped. The routes that save, edit or import a model answer `409` with the code
`saved_models_moved`. Listing the saved models, testing a connection and
discovering a provider's models still work. The rest of this section describes
how an earlier release saved them, which the move keeps.

An administrator can open **Settings → Models → Add model**, select a provider,
and enter its **API Key** and **model ID**. No endpoint, protocol, Python import
path or thinking template is needed. The model ID is not an enum: any nonempty
ID of up to 200 Unicode characters, without control characters, is accepted.
The provider still decides whether that ID exists and is available to the key.
No model discovery or external model directory is queried.

New entries are enabled by default. The server generates an ASCII internal name
(up to 100 characters) from a bounded slug and a random suffix, checking for
collisions while holding the existing catalog lock. Slashes, spaces, Unicode,
long IDs and identical model IDs do not collide or become filesystem paths.
The default display name combines the provider and model ID. The internal name
is immutable in the Web editor; changing a model ID keeps Agent/thread references
stable. Display name, enabled state, context window, output token cap and vision
support remain available under **Advanced settings**. Vision supports an explicit
on/off override or the provider rule; unknown models default to no advertised
vision/thinking/effort and no assumed context window. This conservative metadata
is not a claim that an unknown model lacks those features. A verified `reasoning`
contract can also be supplied by administrator API clients; it is validated by
`ModelConfig` and interpreted by the existing model factory. Managed effort paths
are restricted to request effort parameters (`reasoning_effort`,
`extra_body.reasoning_effort`, `output_config.effort`, `effort`); they cannot address
SDK credentials, endpoints or adapter fields. Operator YAML contracts are unchanged.

Pack artwork can be shared across relays through `models/makers/`.
For each JSON record set `format` to 1, `id` to the filename stem, `name`
to the display label and `models` to an array of provider-qualified prefixes.
The optional `picture` follows the provider image rules. Matching uses the
most specific prefix after alias resolution. An absent maker image falls
back to a provider image under the maker ID, then to the maker's initial.
Without a match use the original provider's image or initial. A malformed
record is skipped and reported. See the
[pack example](../../deploy/compose/README.md#model-artwork).

Provider routing is data: each model provider's bundled entry in
`packages/harness/deerflow/config/model_providers/`, and
`packages/harness/deerflow/config/saved_model_kinds.json` for what the release
that saved a model knew beyond those entries. A saved model gets its entry's
request for its model ID only if `saved_model_kinds.json` lists that ID for its
kind; any other ID gets the provider's bare request. The admin-only
`GET /api/managed-models/providers` returns IDs, labels and form requirements,
without maintaining another endpoint map in the frontend. The initial presets
are:

| Provider ID | Service / credential scope | Endpoint | Protocol / authentication |
| --- | --- | --- | --- |
| `openai` | OpenAI API | `https://api.openai.com/v1` | Responses for the GPT-6 IDs below; otherwise Chat Completions / Bearer |
| `anthropic` | Anthropic API | `https://api.anthropic.com` | Native Messages `/v1/messages` / `x-api-key` |
| `deepseek` | DeepSeek API | `https://api.deepseek.com` | Chat Completions / Bearer |
| `qwen-cn` | Alibaba Cloud Bailian / Qwen, China | `https://dashscope.aliyuncs.com/compatible-mode/v1` | Chat Completions / Bearer |
| `doubao` | Volcengine Beijing, ordinary API | `https://ark.cn-beijing.volces.com/api/v3` | Chat Completions / Bearer |
| `doubao-coding` | Volcengine Coding Plan, separate key/plan | `https://ark.cn-beijing.volces.com/api/coding/v3` | Chat Completions / Bearer |
| `byteplus-agent-plan` | BytePlus Agent Plan (Personal & Enterprise), separate key/plan | `https://ark.ap-southeast.bytepluses.com/api/plan/v3` | Chat Completions / Bearer |
| `moonshot-cn` | Moonshot / Kimi, China API | `https://api.moonshot.cn/v1` | Chat Completions / Bearer |
| `zhipu-cn` | Zhipu, China ordinary API | `https://open.bigmodel.cn/api/paas/v4` | Chat Completions / Bearer |
| `zai` | Z.AI, international ordinary API | `https://api.z.ai/api/paas/v4` | Chat Completions / Bearer |
| `minimax` | MiniMax, international API | `https://api.minimax.io/v1` | Chat Completions / Bearer |
| `minimax-cn` | MiniMax, China API | `https://api.minimaxi.com/v1` | Chat Completions / Bearer |
| `stepfun` | StepFun, ordinary API | `https://api.stepfun.com/v1` | Chat Completions / Bearer |
| `openai-compatible` | Custom OpenAI-compatible, including unauthenticated local endpoints | Administrator-supplied HTTP(S) base URL | Chat Completions / optional key |

Keys for different regions and Coding Plans are not interchangeable. These
presets do not route China keys to international endpoints or infer a Coding
Plan from the model name. Plans/regions without a preset can use the custom
OpenAI-compatible option if their documented protocol is compatible; native
protocols need a verified backend preset or operator YAML configuration.

The StepFun preset uses the existing `PatchedChatStepFun` adapter to capture
`reasoning` / `reasoning_content` in responses and replay reasoning history.
Both connection probes and chat send the documented `max_tokens` output bound.
Model IDs remain free-form; this provider registration does not infer thinking,
vision or context-window capabilities from their names. The preset is for
ordinary API credentials. Step Plan has a separate `/step_plan/v1` endpoint;
use the custom OpenAI-compatible option for that channel. See the official
[OpenAI migration guide](https://platform.stepfun.com/docs/zh/guides/developer/openai)
and [Chat Completions reference](https://platform.stepfun.com/docs/zh/api-reference/chat/chat-completion-create).

Settings → Models → **Fetch and add models** reads the connection's model
catalog without changing configuration. Administrators can reuse an existing
saved connection without exposing its key, search IDs, select visible results,
and test/add the selection. Each selected new model must pass the existing
streaming tool-call probe before it is enabled. Tests can incur provider charges.
Failures are displayed individually; stop/retry preserves successful imports and
deduplicates by provider, endpoint, credential and model ID. Existing disabled
profiles remain disabled. Renaming and enabling/disabling stay in the model editor.

Discovery uses the provider's model-list endpoint (including Anthropic pagination)
and reports unsupported endpoints for manual entry. It follows no redirects and
caps reads at 20 seconds, 2 MiB and 2,000 model IDs/20 pages; truncated catalogs are
marked. IDs do not establish chat/tool capabilities. No background synchronization
or automatic enabling occurs just because a model appears in the catalog.

Chat model pickers search display names, configured names, IDs and provider labels,
with provider filtering and favorites/recent groups. The eight recent selections
are browser-local and user-scoped, and only currently available models appear.
Selecting a model continues to use the existing conversation/account preferences.

The `openai` preset recognizes the exact IDs `gpt-6-astra`, `gpt-6.1-sol`,
`gpt-6.1-terra`, `gpt-6-sol` and `gpt-6-luna`. They use the Responses API
for both the connection probe and chat, including tool calls and tool-result
follow-ups. Astra and GPT-6.1 Sol require thinking, default to `medium`, and
accept `low`, `medium`, `high`, `xhigh` and `max`. The other three also accept
`none`: disabling thinking uses `none`, while enabling it without an explicit
effort uses `medium`. Generic `minimal` maps to `low`. Image input is enabled.
Explicit capability overrides remain supported; routing stays provider-owned.
Unknown IDs, older OpenAI presets and custom endpoints keep their existing
behavior. See OpenAI's [GPT-6 protocol and parameter guide](https://developers.openai.com/api/docs/guides/latest-model).

The `moonshot-cn` preset recognizes the exact IDs `kimi-k3.1-pro` and
`kimi-k3.1-pro-highspeed`. Both require thinking, preserve reasoning history,
and accept top-level `reasoning_effort` values `low`, `high` and `max`, with
`max` as the default. The existing reasoning contract keeps thinking enabled
when a caller requests it off. Unsupported effort values use the default;
these models do not declare aliases for the generic effort vocabulary.

For these two models at the official `https://api.moonshot.cn/v1` endpoint,
`PatchedChatDeepSeek` omits `thinking` and the fixed sampling parameters
`temperature`, `top_p`, `n`, `presence_penalty` and `frequency_penalty` from
the final request, including values supplied through `extra_body`. Moonshot
uses its fixed values (respectively `1.0`, `0.95`, `1`, `0`, `0`). This rule
also applies to explicit YAML profiles using that adapter and endpoint;
Kimi K2.5, unknown model IDs and custom endpoints retain their existing behavior.
Image capability covers base64/data-URL images and provider file IDs, not
public image URLs; DeerFlow's image middleware uses base64. This declaration
does not add video UI support. See the official
[K3.1 quickstart](https://platform.kimi.com/docs/guide/kimi-k3-1-pro-quickstart)
and [model parameter reference](https://platform.kimi.com/docs/api/models-overview).

Endpoint/auth sources used for these presets include the official
[OpenAI SDK](https://github.com/openai/openai-python/blob/main/src/openai/_client.py),
[Anthropic SDK](https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/_client.py),
[DeepSeek API docs](https://api-docs.deepseek.com/),
[Alibaba Model Studio OpenAI compatibility docs](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope)
and official [DashScope SDK](https://pypi.org/project/dashscope/),
[Volcengine Ark SDK](https://github.com/volcengine/volcengine-python-sdk/tree/master/volcenginesdkarkruntime),
[Moonshot API docs](https://platform.moonshot.cn/docs/guide/start-using-kimi-api),
[Z.AI SDK](https://pypi.org/project/zai-sdk/) (`zai/_client.py` distinguishes the
China and international endpoints), and
[MiniMax OpenAI API docs](https://platform.minimax.io/docs/api-reference/text-openai-api)
with the official [MiniMax MCP region settings](https://github.com/MiniMax-AI/MiniMax-MCP).
The existing `config.example.yaml` documents Ark Coding Plan and the model-specific
DeepSeek, Kimi, GLM, Anthropic, Doubao and MiniMax parameters. During implementation,
restricted documentation hosts were not reachable; accessible official SDK
source/package metadata and repository examples were checked instead. Vendor
availability and live credentials must be verified separately.

All selected adapters and SDK dependencies are already installed by the locked
harness dependency set (`langchain-openai`, `langchain-anthropic`,
`langchain-deepseek`). Anthropic uses its native SDK. The existing patched
DeepSeek adapter is also used as a Chat Completions adapter where reasoning
history and `max_tokens` must be preserved; this does not select a DeepSeek
endpoint or infer DeepSeek capabilities for those vendors. MiniMax keeps its
existing adapter for reasoning fields and user-message name normalization and
uses its documented `max_tokens` wire parameter. MiniMax defaults to temperature
1.0; Anthropic has a default output budget of 4096 because Messages requires an
output cap. These request defaults are separate from model capability rules.

To add a preset, append a stable ID and verified endpoint, adapter, protocol,
authentication/SDK parameter mapping and required request defaults to `PROVIDERS`.
Add model capability rules only for explicit verified IDs in `_capabilities`;
never use a substring match or enable vision/thinking for an entire vendor.
Keep unknown models conservative. Add an offline real-SDK transport regression
for routing, authentication, streaming, tool choice and token limits, plus
positive and negative capability-rule cases. The frontend discovers the new
entry from `/providers`; it should not gain a routing map.

On a deployment whose connections are written by tenants
(`DEER_FLOW_TENANT_WRITTEN_ENDPOINTS=on`; see
[MCP Server Configuration](MCP_SERVER.md#deployments-whose-connections-are-written-by-tenants)),
the address of a custom OpenAI-compatible model must be a public HTTP(S)
address, or an exact `host:port` pair listed in `DEER_FLOW_PRIVATE_ENDPOINTS`:

- Save, test, discover and import refuse another address with HTTP 422
  `{"code": "endpoint_not_public", "message": "Custom model endpoints on this
  deployment must use a public HTTP(S) address."}`. Saving a model switched
  off is not checked, so an earlier model can always be switched off.
- Every request of a custom model, and discovery, uses the deployment's
  public-endpoint HTTP clients: the address is checked again and the request
  goes to the address that was checked, no redirect is followed, and proxy and
  certificate-authority settings from the environment, `OPENAI_PROXY`
  included, are not used (a listed HTTPS endpoint needs a publicly trusted
  certificate). A custom model's requests carry no `OpenAI-Organization` or
  `OpenAI-Project` header. A listed endpoint is reached by ordinary name lookup. Each
  request opens a connection of its own, so a custom model pays a name lookup,
  a TCP connection and, over HTTPS, a TLS handshake on every request. A custom
  model whose provider class cannot take those clients is not built.
- Nothing stored is changed. A custom model saved earlier at another address
  stays in the list with its key and can be edited or switched off; chats that
  use it fail until its address is public or listed.
- A model of any kind that cannot be built reports the fixed sentence "This
  model could not be built", which quotes no setting. The Gateway log has the
  error's type and, for a validation error, the names of the fields that
  failed, never what they held.

Models in `config.yaml`, in an operator's models file and of the fixed
provider catalog are otherwise not affected, whatever their address, unless
their profile sets `endpoint_policy: public`. A profile with that field is
built like a custom model on such a deployment: it gets the public-endpoint
HTTP clients, its class's proxy field is set to none, ready-made SDK clients
among its settings are dropped, and its requests carry no organization or
project header. Such a profile must give its own address (`base_url`) and key
(`api_key`). Without `DEER_FLOW_TENANT_WRITTEN_ENDPOINTS=on` nothing changes.

`PUT /api/managed-models` and `POST /api/managed-models/test` keep their existing
`{config, expected_revision}` envelope. A preset create needs only
`config.provider`, `config.model` and `config.api_key`; omitted `name` and
`display_name` are generated. User capability overrides are optional. Preset
requests reject endpoint fields (even `base_url: null`), `use`, protocol and
other routing overrides. Updates carry the unchanged internal name and current
revision; stale updates return 409. Validation responses do not echo input
objects, keys, headers or provider response bodies.

An omitted API key on edit retains the existing key only for the same provider
and custom endpoint. An empty string explicitly clears it; password masks are
rejected. Preset models require a key to be enabled, so disable the model before
clearing its key. A provider/custom endpoint switch clears the test result in the
Web editor and requires a new key for authenticated presets. The server also
refuses to inherit the old connection's credentials. Unauthenticated custom
endpoints can continue to use no key. Do not send catalog responses back as PUT
payloads: use the editable fields and `expected_revision`, omitting secret status,
source metadata and preset endpoints.

Old `provider: openai-compatible` records retain their names, revisions, encrypted
keys and endpoint semantics. Official HTTPS DeepSeek endpoints (root or `/v1`,
default port) continue to use the legacy DeepSeek adapter. A proxy with a
DeepSeek-like model ID remains a generic custom OpenAI-compatible endpoint.
Reads and startup do not rewrite or migrate the encrypted catalog.

Managed entries are merged after YAML models. YAML names win and conflicts are
shown by the management list; YAML and `$ENV_VAR` references are unchanged.
Disabled entries are omitted from future model lists. Saving changes the catalog
signature, so subsequent requests get a fresh `AppConfig` without a Gateway
restart. Already-returned snapshots, active runs and explicitly injected configs
remain authoritative. The Web editor invalidates both the management query and
`MODELS_QUERY_KEY`, refreshing the existing chat and Agent pickers. Ordinary
users retain the existing model-use authorization; only administrators can
manage the shared catalog. Static/demo mode disables management.

Testing never saves the draft. It constructs the same resolved `ModelConfig`
through `create_chat_model` as chat, with tracing disabled, no SDK retries, a
15-second SDK timeout and a 20-second overall deadline. Optional thinking is
disabled for the short probe. Required-thinking models use automatic tool
selection and a bounded 2048-token budget; ordinary probes use 32 output tokens.
For an unknown third-party preset, automatic selection avoids assuming forced
tool support. Responses are limited to 256 chunks and 16384 accumulated content
and tool-argument characters. The result distinguishes missing keys,
authentication failure, connection failure, absent tool calls and output limits.
An edit can use its saved key only with the current revision and same connection.
A passing probe establishes streaming/tool connectivity, not every agent or
vision/reasoning workflow. Missing preset credentials stop before network access.

Offline tests replace only HTTP transport, using actual LangChain/vendor SDK
serialization. Live tests are opt-in, skipped without credentials and disabled
in CI. To test a preset manually, securely export `MANAGED_MODEL_TEST_API_KEY`,
`MANAGED_MODEL_TEST_PROVIDER` and `MANAGED_MODEL_TEST_MODEL`, then run in `backend/`:

```bash
DEER_FLOW_RUN_LIVE_TESTS=1 uv run --no-sync pytest tests/test_managed_presets_live.py -q
```

These requests may incur provider charges and do not save credentials. Keep the
existing DeepSeek live suite for the legacy custom endpoint and tool-history path.

**Backup and recovery:** keep the entire `$DEER_FLOW_HOME/managed-models/`
directory on persistent storage, including the matched `catalog.enc` and `key`.
Take a consistent backup while writes are paused (or through a filesystem
snapshot); restore the pair together with restrictive filesystem permissions.
Share the same directory across workers/replicas that need the same catalog.
The existing thread/process locks, atomic writes and Fernet encryption remain;
SQL does not replicate these files. Anyone able to read both files can decrypt
the credentials. A missing/wrong key or corrupt catalog fails closed; restore a
matched backup instead of generating a new key or deleting the encrypted file.

#### Company model keys

For qualification on a test system, use `HARTMESH_MODEL_VERIFY=on` in
Compose. Leave it unset elsewhere. Other values fail rendering. The
corresponding configuration field is `product_pack.model_verification`
(boolean, false by default). This lets administrators try providers without
a verification date. Removing the flag prevents new registrations with
those providers and leaves saved credentials operational. Follow the
[provider checks](../../deploy/compose/README.md#checking-a-model-provider)
before marking a catalogue entry verified.

An administrator can save the company's own keys through
`/api/company-model-keys`, each with the models chosen from it. Those keys
answer model calls; the store in the Gateway's database is read at start and
again after every change, with no restart. A change applies from the next
message; a run already under way finishes with the keys it started with. The
Gateway holds them in its own process, so with more than one Gateway process
another process sees a change only at its next start.

Adding a key, replacing it and choosing its models test each model with one
short message, up to five at a time, each within 20 seconds and all within
five minutes. The answer is `application/x-ndjson`: one JSON line per model
as its test ends (`id`, `ok`, and for a failure `code` and `message`), then a
last line with the whole answer and the results in the order chosen. A test
says `refused` (the key was not accepted), `limit` (the key is at its limit),
`model` (this key cannot use this model: HTTP 403, 404 or another 4xx but
429), `not_now` (HTTP 429 with no known quota error), `no_answer` or
`timeout`. Provider rules take precedence. The Gateway commits the
successful models in a single transaction even if the
administrator has closed the page; a Gateway that stops first saves nothing,
and neither does one that finds the person no administrator any more. A refusal
before the tests begin keeps its HTTP status; a save that fails at the end is
told in the last line's `code` and `message`. A key saved at an address its
provider description no longer gives is marked `address_changed: true` in
the list, and looking again or choosing its models answers `409
address_changed`. Chats keep sending it to the address it was saved with.

The `choices` read reuses the last successful listing or, for an older key,
its current selection. Run `discover` to refresh the listing. It reports
additions relative to the previous refresh. A replacement with missing or
rejected models needs confirmation with the IDs to keep. A replacement
cannot proceed if every test fails or if the default depends entirely on
this key and fails its test. Confirmation retries the retained IDs and
tolerates temporary failures.

The entries of `models:` and the saved models stay what people choose from. A
company key's model is added to every entry with the same `model_provider` and
`model`, and to every entry the provider description's `same_as` maps it to.
An entry without `model_provider` is never joined: the key's model is then
listed as a row of its own.
The list of models still shows each entry once, with its own name, display
name and place, and with the `model` identifier the entry gives, whichever
key is tried first (for a model no entry has, its own provider's identifier,
not a relaying provider's). A model that matches no entry is listed after them as
`{model provider}:{model}`. For a key at a typed-in address it is
`{model}@{digest}`, the digest a short hash of the address: every member
receives the list, so it never carries the address.

For each entry, company keys marked to be used first are tried first, oldest
first, then the entry's own key, then the remaining company keys, oldest first.
A key at the entry's own provider sends the entry's own request with a
different key; a key at another provider is called the way that provider's
description says. A custom agent's own `temperature` and `max_tokens` apply
to each of the entry's keys; another model standing in for it gets neither.
Moving on to the next key follows the rules of *Which model
answers when one cannot* below: after DeerFlow's retries for an unavailable
provider, a throttled burst or an empty answer, and without them for a key
used up or refused or a model withdrawn. When none of its keys can answer,
the other models of the list stand in. People are never told
which key answered. A key at the entry's own
provider is paced by the entry's `request_admission`, with a separate budget.
A key the wrapping secret does not open is skipped, with a warning in the
Gateway log. So is a key the model factory would refuse to build before any
call: for example, where `DEER_FLOW_TENANT_WRITTEN_ENDPOINTS=on`, an Anthropic
key at a typed-in address, since Anthropic's client cannot take the HTTP clients
described below. A warning in the log carries that key's provider and id
(not its secret), and the entry's other keys answer. When an entry has no other way
to call its model, the refused keys are all kept: the model stays in the list
and its calls go on failing. Without the wrapping secret no company key is read at all. Where `DEER_FLOW_TENANT_WRITTEN_ENDPOINTS=on`, calls with a key
at a typed-in address, or one away from its provider's own address, use only
the HTTP clients that refuse private addresses.

#### Web search administration

When the Gateway has a search service, an administrator signed in through
a browser can read `GET /api/ai-models/web-search`. It returns the current
selection, available searches and a version. Send that version, the entry
ID and an action to `POST /api/ai-models/web-search` with the session's
CSRF header. Use a row ID to choose, check, replace or remove an entry.
Use an offer ID to add a key. Only add and replace accept a `key` in the
JSON body. Saved keys show at most their last four characters.

After a `409 stale` response, refresh the list before making another
change. A `429 too_many` response means checks must wait. The routes
return `503 unavailable` if the Gateway has no search service. Without a
`web_search` entry in `builtin_search_tools`, the configuration's own tools
search and nothing can be chosen here: the GET answers
`{"source": "configuration"}`, and the page says who manages the keys.
Search pictures require the same administrator session.

The search used is the administrator's choice, then `web_search.default` in
the model lists, then the first search with a key in catalogue order (a
company key before one in the environment), then the built-in one. Tools read
it at each call, and the built-in search answers in the same call when the
chosen one fails. `cn models` reports it under `web_search`.

The earlier list, history, PUT and test under `/api/provider-keys` answer
`409 moved`. Model provider pictures and the catalogue remain under
`/api/provider-keys/catalog`. `DELETE /api/provider-keys/{provider}` clears
only a credential the move below left behind, where the operator's policy
permits, and leaves company keys and the stored history alone.

#### Models switched off and the default model

The routes under `/api/ai-models` (`PUT /switch`, `PUT /default`) let an
administrator turn a model off and pick the default model; the Gateway's
database keeps both, and they apply from the next message. A model switched
off is out of the list, of every stand-in line and of the default, whichever
key would serve it. Whichever model comes first is the default in force. In
order of precedence: a model an administrator picked, while it is on; the
`default` the model lists name; the default kept at the upgrade; the first
model on. A switch or a picked default stays with the row bearing its name,
whatever model that row is; it goes to its model only when a change of keys
renames the row (a key-only row taking a setting's name in the lists, or
giving it back). Run one Gateway per
database while these choices are in use: a second Gateway process keeps
offering a model switched off until it restarts.
A company key change that would take the default's model away is refused
with `409 default` while any model stays on, and with `409 last_model` when
it would leave none; the company keys routes accept the latter with
`last_model`. With no model on, a message has no model to go to and
`cn models` exits 1.

A disabled or removed model can still be named by a conversation, a chat
app pin, a custom agent or a scheduled task. The default at the start of
that run handles the message. Each response emits `llm.stand_in` with
`not_offered: true` and `reason: no_longer_offered`
(`asked` is null once the model is gone from the lists). A custom agent's chat
uses the agent’s model when available. If permissions exclude the default,
the first permitted model takes its place. A run cannot start
without an enabled model (`no_model`, HTTP 409). An explicit request
for a disabled or missing model returns HTTP 400 with `detail.code` set to
`not_offered`. A model set for titles, summaries, input polish, the goal
evaluator or the skill scanner that is not offered gives way to the default.
`GET /api/models` marks each model's `default` (for that reader) and
`answering` (a key is available now). Only administrators receive the
`provider` field. Saving an agent with its stored model unchanged keeps
that model. Choosing an unavailable model instead returns `422`.

#### Keys and models saved by an earlier release

**Take a backup of the data disk before upgrading, and keep it.** At start,
before it builds anything from the configuration, the Gateway moves what an
earlier release saved into the company model keys:

- **A model key saved under Provider keys** is written as a company key at
  each provider the setting's rows name, marked with the setting and carrying
  those rows, each with its name and fields. Where the environment also has a
  key for the setting, the company key is marked used first, which is the
  order the earlier release applied. An earlier-form `HARTMESH_MODELS_FILE`
  never applied stored keys, so under one the company key carries no rows.
- **A search key saved there** becomes the company's key for its service, so
  the same search goes on answering. A key whose service the installation
  changed or no longer describes stays, unused, and still keeps the
  environment's key for its setting out.
- **A saved model** becomes a model of the company's key at its provider or
  address. It keeps its name, its place and every setting it was saved with,
  so a person's or an agent's chosen model still names it. A disabled model
  is not listed. A disabled preset model saved with no key has nothing to
  move, and is dropped with the file; a disabled `openai-compatible` model
  moves, and stays disabled.
- **A key whose ciphertext no longer opens** is kept, marked, and not used: the
  provider's own key from the environment answers instead. `cn models` names it.
  A later start with the secret it was saved under (current or previous) reads
  it again. While such a key is left, or any key saved under Provider keys
  (search keys included) or company key that neither secret opens, the saved
  models stay in the saved-models file, so their keys are not sealed under a
  secret that may be the wrong one; `cn models` says so. Start with the secret
  the keys were sealed under as `HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS`, or
  remove that key (with the DELETE endpoint above while it is still under
  Provider keys, under the company
  keys otherwise), and the next start moves them. A company key the current secret does
  not open is also named by `cn models`; the previous secret reads it again.

A key or saved model whose provider the installation's catalogue no longer
describes is not moved: the key stays under Provider keys, where it can be
removed but not replaced, and the model stays in the
saved-models file. So does a saved model this release cannot build; the
Gateway log names it. A setting whose value is already another setting's
company key at one of its providers stays under Provider keys too: a company
key stands for one setting.

The keys are written in one transaction, and the earlier rows are deleted in
it only after every key has been read back from the database. The same
transaction records each saved model written, by name and revision. The moved
models then leave the saved-models file; the file is removed once it is empty,
and its key file after it. A failed or interrupted move loses nothing: what
was not moved stays where it was, and a later start completes the move. Until
then a model key or saved model there keeps working, and a search key there
is unused. Keys are matched by decrypted value, so a later start writes no
second key for a value; a recorded model it still finds in the file is only
taken out of it, so a change made since to its key is kept. Until then the
file does not serve it: the model is served from the company's store alone. During a rolling
upgrade, a model that a Gateway still on the earlier release saves after the
move read the file is kept, and moved at the next start. A Provider keys row
that such a Gateway changes or removes while the move writes rolls the whole
transaction back; the next start moves what is stored then.

Without `HARTMESH_PROVIDER_KEYS_SECRET`, nothing moves. The saved-models file
keeps serving its models, no model key can be added until the secret is set,
and the saved-models routes still answer `409 saved_models_moved` to every
save and import. Once the secret is set, the next start moves what the rules
above move.

After the move, **Settings → AI models** manages every key. A value that is
already one of the company's keys at that provider joins that key, unless it
stands for another setting: the key keeps who added it, and becomes used first
only if the moved key was. A later start that reads an unreadable key again
does the same.

**Rolling back.** The Provider keys rows and the saved-models file are not
kept. To return to the earlier release, restore the pre-upgrade backup; keys
added after the upgrade are lost. Downgrading migration `0069` is not a way
back: it drops the marks the move wrote (`setting`, `unreadable` and
`own_first` on each key in `company_model_keys`, and `setting` on each history
record in `company_model_events`) and its record of moved models
(`company_moved_models`). A saved-models file still on disk would then be
moved again at the next upgrade, over any change made since to those models'
keys, so whoever downgrades anyway deletes that file first once the move has
committed.
`cn models` says so under `company_keys` once a key has moved. It lists each
key saved under Provider keys and each saved model not moved, one line each
with why: its model provider is not in the catalogue, another setting's company
key already holds its value, this release cannot build it, the secret is not
set, a key neither secret opens holds the saved models, the saved-models file
cannot be read, or the Gateway log explains it. Search keys not moved are
listed under `web_search`; dropped models are not listed. Otherwise it says that a saved-models file left on disk is no
longer served. A custom model saved with no key shows `no key` and no
characters. A moved key's `added_by` is who saved it under Provider keys; a
saved model's key gives none, and the move's own name appears only in the
keys' history (`company_model_events`). A row that the company's key for its setting carries says
so, and `cn models reach SETTING` lists what that key reaches.

#### Which model answers when one cannot

The Gateway gives every model people can choose up to eight stand-ins, its
line, in this order: the model's remaining keys, as they are tried; the
default model (the top of the list) when another model was chosen; the
remaining models from top to bottom. Models people cannot choose are left
out. A key that this cut leaves out, yet that some offered model uses, is
then seated: in an empty slot while fewer than eight are taken, otherwise in
the rearmost slot held by a key that already appears. The chosen model's own
key counts as appearing, since the model itself uses it. With ten models on
ten keys no key appears twice, so the two keys left over are not seated, and
the Gateway log names each once. Company keys or none, the same holds. A key
added, removed, or moved to first or backup in **Settings** rebuilds every
line, and the message after it reads the new one; a started run keeps its own.

A `fallbacks` list in a model list or `HARTMESH_MODELS_FILE` no longer
chooses anything: the line above takes its place, and the file still loads.
`render_config.py --check`, `cn models` and `cn models --check` print one
note per entry that still has the field, naming it; the note is not a fault.
A name in it that no entry of the file has still refuses the file.

The next place is asked when the one before cannot answer: its key is used
up or turned away, its model is gone, it did not answer, or it rejected the
message. A rejection (status 400, 413 or 422) ends the message only when the
chosen model's listed provider made it, through one of that model's keys:
the provider named by its list entry, or for a model no list entry offers,
its first key's. A key at a different provider that the catalogue's `same_as`
joins to the model may refuse what the listed provider would take, so its
rejection counts as another model's, and the next place is asked. When every
place tried rejects, people read the first rejection's sentence, which names
that model. Once a place failed in another way (no answer, a key used up or
turned away, a model gone) or was passed over, a later rejection tells people
that no model can answer, and the message's `error_reason` is the chosen
model's own last failure in the run, or `did_not_answer` when it had none. An answer through
another key of the chosen model is that model's answer. An answer by another
model adds an `llm.stand_in` event to the run's events: which model was
chosen and which one replied, by the names people know, why, and the id of
the reply's message; entries, keys, model providers and addresses stay out of
it. A subagent's stand-in is recorded in its parent run's events too, with the
subagent's `task_id`. The run's `llm.error` events hold one failed call each.
A failure through one of a model's keys that moves the call on to another of its
keys, chosen model or stand-in, carries `administrators_only`, and the run's event list gives it
to administrators alone: a model answered through its next key shows a person
nothing of the key before. A failure that ends the message there, such as the
chosen model's own rejection or a refusal no sign explains, is listed to everyone,
as are other failures. A session other than an administrator's reads `error_type`
as `model_failure`, never the client's class name, and an event stored by an
earlier release with the error's own text reads `did_not_answer`. The Gateway
log and the stored journal keep every failure.

What a run finds lasts until it ends, and its subagents read it too. A key
found used up or refused is not called again by any place, and a model found
withdrawn is not asked again through that key. Attempts follow DeerFlow's
`llm_call.retry_max_attempts` (a 503 included), with three exceptions. While
another place remains, a call that was accepted and then fell silent, or that
asks for a pause above 10 seconds, is tried once. Once two models gave no
answer from one address, every further model there is tried once. When
nothing remains, the pause before a retry is 30 seconds at most.

After a call falls silent at an address, each later call there that still
has a place behind it, the chosen model's and a subagent's included, has 30
seconds to start its answer or is cut off. The 30 seconds begin once the
model's `request_admission` grants its slot. A chunk with no text, reasoning
or tool call in it, such as the role-only opening of an OpenAI stream, is not
a start; a reasoning model's thoughts are, when its client streams them.
After the start only the model's own time limit counts. The last place, any
place at an address that has not fallen silent, and a client that cannot
stream (Codex) keep their own time limit. So a person waits a full time limit
at the first silent call of an address; later places there get up to 30
seconds each to start, plus any pacing wait and the time the answer takes.
A synchronous call, as the embedded client makes, cannot be stopped once cut
off: it runs on in its thread, outside `max_concurrent_llm_calls`, until its
next chunk or its own time limit, and while four of them run, further
synchronous calls are not cut.

Each model with a place in its line is built with no retries in its client,
and `ClaudeChatModel` and `CodexChatModel` with `retry_max_attempts: 1`, so
the handler sees every failed call; a model with no place keeps them.

What a run finds is held in the Gateway's memory until the run ends. This
behaviour is designed for one Gateway process per installation; more than
one is not covered.

#### Keys and models in a state, and `try_again`

Beyond one run, the Gateway's database can hold a state: a key at its limit
(`at_limit`) or refused (`refused`), or one model through one key that does not
answer (`not_answering`) or is no longer offered (`gone`). For as
long as it lasts, nothing under it is called: it is dropped from every model's
stand-ins, the model's name moves to the earliest of its keys that is free, and
a model with no free key is still listed (and may still be the default) but
replies to each message straight away with the same first sentence a failed
message gives, sending no call. No title, summary or memory comes from such a
model; they wait for a later message. Each change applies from the following
message; a run already under way keeps the line it began with.

A state is started, changed or cleared only by a probe the Gateway sends: a
fixed one-line prompt, containing no user data, through one key to one model,
tried once and cut off after 30 seconds regardless of the row's own timeout
or retry settings. Probes go out:

- right after a message fails because, by the provider's signs, the quota is
  used up, the key is rejected or the model has been withdrawn, or because the
  model kept failing through every retry. That message is passed to the next
  model immediately; the state starts, dated by the probe, only if the probe
  fails for the same reason. Rejections (as above) and
  models already in that state trigger no probe;
- right after a message is refused (an authentication or quota failure, or
  an HTTP status read as a refusal) with no sign the provider's entry
  recognises: at most one probe per key every 10 minutes. If the probe is
  refused the same way, the Gateway records a note on the key, shown as
  `refuses, reason unknown`, holding the HTTP status, the provider's code and
  when it was first seen. Unlike a state, a note sets nothing aside:
  messages still go through the key and nothing takes its place. A reply
  to a message through the key, a "Check again" that succeeds, or a new value
  of the key clears it; a title, summary or memory call that the key answers
  does not. Writing or clearing a note adds nothing to the record of changes
  a state keeps. A probe that sent nothing (it could not be built, or its
  sender failed) does not count against the 10 minutes. Use the status and
  code to add a sign to the entry;
- when a message comes in after a state's pause is over: a single probe per
  key, no matter how many messages arrive. Success clears the state; the same
  failure doubles the pause; a different failure switches the state to that
  kind. When a used-up or refused key gets a probe with no reply, or one
  failing in a way no sign explains, that counts as the same failure. A message holds for this
  probe only when no model that could serve it is available; otherwise it
  proceeds immediately. The model it holds for is the one it names, else its
  agent's own model, else the default. A probe of a key's state goes through
  a model of the key that is not set aside on its own, so a message may hold
  for a probe sent through another model of the same key. It holds 90 seconds
  at most, then proceeds as if no probe had been due. No messages, no probes;
- on demand, from an administrator's "Check again" (for one model, through
  each key its row has, or for a noted key) or an operator's
  `cn models check SETTING`. Success clears the state and the note; failure
  records nothing. The two share a budget of five checks per minute.

A probe that could not be built (its entry or model is gone) sends nothing
and changes nothing. Every probe logs one line: outcome, HTTP status and
provider code, and the setting (or `a company's key`); no key and no provider
text. The code is the provider's error code, with anything shaped like a key
removed and cut to 64 characters. Run a single
Gateway per installation: it keeps the states in memory and sends the probes.
It re-reads the store when admitting a run, and reloads only if another
process (`cn models check`) changed it.

For a key that a setting names, the state outlives a restart only while the
setting's value is unchanged; for a model's own key that no setting names (a
saved model still served from its file, or a row the policy does not list),
while that model's key is unchanged. The Gateway stores a keyed digest of the
value (never the key itself), and at start it drops the state when the value
differs, is empty, or `HARTMESH_PROVIDER_KEYS_SECRET` is missing. Replacing
or deleting a company key drops its states and its note, along with the
states of models it stopped serving; so does a start that moves a newer value
saved under Provider keys into a company key. A note of a setting's key ends
at start when the setting's value differs. Each start and end of a state writes one log line with the
setting (or `a company's key`), the provider and the kind.

`try_again` in a model list sets, per state, the first wait and the longest one
in whole minutes (1 to 1440): `{first, longest}`. The wait doubles from `first`
up to `longest`; a later list with a shorter `longest` caps a wait already
reached. A customer file's values replace the pack's, which replace the
built-in ones: `at_limit` 10 and 60, `refused` 60 and 60, `not_answering` 2 and
15, `gone` 60 and 60.

```yaml
try_again:
  not_answering: {first: 5, longest: 5}
```

#### MindIE XML tool arguments

The MindIE adapter (`deerflow.models.mindie_provider:MindIEChatModel`) parses XML
tool calls before decoding escaped newlines in the remaining reply text. JSON
objects and arrays keep their original escapes during parsing, so `\n` inside a
JSON string becomes a newline through JSON decoding and `\\n` retains a literal
backslash. The existing Python-literal fallback also parses the original value.

Non-JSON raw-string parameters retain the gateway's multiline compatibility:
literal `\n` outside fenced code becomes a real newline, and surrounding
whitespace is trimmed. Escapes inside matching triple-backtick or triple-tilde
fences remain unchanged; an unclosed fence preserves the rest of the reply. This keeps
multi-line file content and commands working. Raw strings cannot distinguish an
intended literal `\n` from a gateway-escaped newline; structured JSON parameters
avoid that ambiguity. Numeric conversion failures and unsafe Python-literal
containers retain the entire original argument rather than rewriting it.

The same behavior applies to synchronous generation, asynchronous generation,
and both synchronous and asynchronous streaming. Tool-enabled streams use
non-streaming generation followed by simulated chunks, even with a
`streaming: true` model default; native no-tool streams carry the fence state
across chunks. Native tool-call arguments remain unchanged.
No additional configuration is required.

#### Gemini via Google's OpenAI-compatible endpoint

With thinking enabled, Gemini signs tool calls. On OpenAI-compatible addresses the signature is found at `tool_calls[].extra_content.google.thought_signature` ([Google Cloud's Chat Completions examples](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking/thought-signatures)) or, through some gateways, at a `thought_signature` field on the tool call. Of parallel calls in one reply only the first is signed. Every later request that replays those assistant messages **must** send each signature back on its call, or the API returns:

```
HTTP 400 INVALID_ARGUMENT: function call `<tool>` in the N. content block is
missing a `thought_signature`.
```

Standard `langchain_openai:ChatOpenAI` keeps neither when it reads a reply. Use `deerflow.models.patched_openai:PatchedChatOpenAI` instead: it keeps the signatures of whole and streamed replies (with the call's `id` and `index`, in `AIMessage.additional_kwargs["tool_calls"]`) and sends each one back where it was found, only to the service that made it: the entry holds a short digest of the configured `base_url`, never the address. Another Gemini model at that address gets the signature; a model at another address does not. Models of different makers behind one gateway address share it:

```yaml
models:
  - name: gemini-3.1-pro-preview
    display_name: Gemini 3.1 Pro (Thinking)
    use: deerflow.models.patched_openai:PatchedChatOpenAI
    model: gemini-3.1-pro-preview
    api_key: $GEMINI_API_KEY
    base_url: https://generativelanguage.googleapis.com/v1beta/openai/
    max_tokens: 16384
    supports_vision: true
    reasoning:
      thinking: required
      dialect: none
      effort:
        values: [minimal, low, medium, high]
```

This example targets Google's official endpoint. Its [OpenAI compatibility API](https://ai.google.dev/gemini-api/docs/openai#thinking) accepts `reasoning_effort`; `extra_body.thinking` becomes an unsupported top-level `thinking` field and causes HTTP 400. Gemini 3.1 Pro cannot disable thinking, so `thinking: required` keeps it enabled even when a caller requests otherwise, while `dialect: none` prevents a provider-specific thinking toggle. Omitting effort uses the model's default.

If you copied the previous example, replace its `supports_thinking`, `when_thinking_enabled`, and `when_thinking_disabled` settings with the `reasoning` block above. Third-party gateways may require different model IDs and reasoning parameters; follow that gateway's documentation instead of reusing Google's profile unchanged.

**MiMo with thinking via OpenAI-compatible API**:

MiMo returns `reasoning_content` on assistant messages in thinking mode. In multi-turn agent conversations with tool calls, subsequent requests must preserve that historical `reasoning_content` on assistant messages or the MiMo API can return HTTP 400. Standard `langchain_openai:ChatOpenAI` drops this provider-specific field, so use `deerflow.models.patched_mimo:PatchedChatMiMo`:

For pay-as-you-go API keys (`sk-...`), use `https://api.xiaomimimo.com/v1`. For Token Plan keys (`tp-...`), use the regional Token Plan Base URL shown in the MiMo console, such as `https://token-plan-cn.xiaomimimo.com/v1`. MiMo documents these key types as separate and non-interchangeable.

`PatchedChatMiMo` is model-id agnostic. Use it for every MiMo thinking model entry you configure, including model entries referenced by `subagents.*.model` overrides (for example `mimo-v2.5-pro`, `mimo-v2.5`, `mimo-v2-pro`, `mimo-v2-omni`, or `mimo-v2-flash`).

```yaml
models:
  - name: mimo-v2.5-pro
    display_name: MiMo V2.5 Pro
    use: deerflow.models.patched_mimo:PatchedChatMiMo
    model: mimo-v2.5-pro
    api_key: $MIMO_API_KEY
    base_url: https://api.xiaomimimo.com/v1
    max_tokens: 8192
    supports_thinking: true
    supports_vision: false
    when_thinking_enabled:
      extra_body:
        thinking:
          type: enabled
    when_thinking_disabled:
      extra_body:
        thinking:
          type: disabled
```

`PatchedChatMiMo` preserves MiMo's `choices[].message.reasoning_content`, streaming `delta.reasoning_content`, and request-history assistant `reasoning_content` fields. It does not reuse the DeepSeek provider.

### RAGFlow Knowledge Retrieval

RAGFlow integration is disabled by default. It adds one read-only Agent tool,
`knowledge_search`. DeerFlow does not persist a copy of dataset or document
metadata; RAGFlow is the sole source of truth. The configured API key is
tenant-scoped. An optional operator-controlled `datasets` list restricts every
Agent on this deployment to the same dataset-ID allowlist; omitting it searches
all datasets visible to that tenant API key. An explicitly empty `datasets: []`
is rejected rather than being treated as tenant-wide access.

```yaml
tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.community.ragflow.tools:knowledge_search_tool
    base_url: http://localhost:9380
    api_key: $RAGFLOW_API_KEY
    datasets:
      - 0123456789abcdef0123456789abcdef
      - fedcba9876543210fedcba9876543210
    timeout: 30
    page_size: 8
    similarity_threshold: 0.2
    vector_similarity_weight: 0.3
    top_k: 256
    max_chars_per_chunk: 800
    max_total_chars: 8000
```

The tool is opt-in through the normal `tools:` list. `datasets` is optional but,
when present, must contain at least one ID. If
it contains RAGFlow dataset IDs selected by the deployment operator, DeerFlow
does not validate their existence while loading configuration; on each search
it verifies them with ID-filtered requests. If `datasets` is omitted, each
search paginates through the tenant-visible dataset catalog. Both paths resolve
current names, embedding models, and chunk counts. Empty datasets are ignored;
an empty dataset that has no embedding-model metadata is also skipped with a
server warning. The remaining datasets are grouped by the exact embedding-model
identifier and each group is sent to RAGFlow with a non-empty `dataset_ids`
list. At most four groups are retrieved concurrently. Because raw similarity
scores from different embedding spaces are not globally comparable, DeerFlow
preserves each group's RAGFlow ranking, interleaves equal rank positions, omits
score labels when more than one group is searched, and applies `page_size` as a
single global chunk limit. If any searchable group fails, the whole tool call
fails rather than silently omitting part of the configured scope. A deleted or
inaccessible configured dataset identifies its ordinal entry in
`knowledge_search.datasets` and produces guidance to check `config.yaml`.
Dataset IDs and catalog listing are not exposed to the Agent.

Use an allowlist to narrow the tenant-wide scope; compatible embedding models
are no longer required across selected datasets. `base_url` must not contain
embedded username or password information. For Docker or Kubernetes, it must be
reachable from the Gateway container or Pod; `localhost` refers to that
container or Pod, not the host machine.

This integration is retrieval-only. Dataset creation, uploads, parsing, and
deletion remain in RAGFlow and are not exposed as Agent tools, workspace pages,
or DeerFlow APIs. The authenticated `/api/knowledge/retrieval-catalog` routes
exist only to populate the custom-agent chat selector. The provider-neutral
`knowledge_base` block only gates DeerFlow's knowledge capability and selector;
configure the RAGFlow connection and retrieval defaults on the
`tools[].name: knowledge_search` entry shown above:

```yaml
knowledge_base:
  enabled: true
  scope_selection_enabled: true
```

When enabled, include the `list_knowledge_bases` tool entry shown above if the
model should be able to discover configured dataset names. The frontend uses
`GET /api/features -> knowledge_base` only to gate the custom-agent chat
selector. RAGFlow API keys and dataset UUIDs are never returned to the browser
or model. Do not put RAGFlow-specific connection, allowlist, or retrieval
parameters in `knowledge_base`; they are read only from the provider tool
entry, so different knowledge providers can use their own settings.

### LightRAG Knowledge Retrieval

LightRAG integration is disabled by default. It is an alternative provider for
the same read-only `knowledge_search` tool: an operator picks RAGFlow or
LightRAG by which entry appears in the `tools:` list — the two entries share
one name, and on duplicate names DeerFlow keeps the **first** configured
entry, so configure exactly one. Requires LightRAG v1.4.9 or newer: v1.4.8
introduced the data-retrieval endpoint but returned a pre-envelope response
shape, and the `status`/`data` envelope plus the citation fields consumed
here shipped in v1.4.9. DeerFlow does not persist any index
metadata; LightRAG stays the sole source of truth, and the deployment's
single indexed workspace is always searched.

```yaml
tool_groups:
  - name: knowledge

tools:
  - name: knowledge_search
    group: knowledge
    use: deerflow.community.lightrag.tools:knowledge_search_tool
    base_url: http://localhost:9621
    api_key: $LIGHTRAG_API_KEY
    mode: mix
    timeout: 30
    top_k: 60
    chunk_top_k: 8
    max_chars_per_chunk: 800
    max_total_chars: 8000
```

The tool is opt-in through the normal `tools:` list. Retrieval uses LightRAG's
`POST /query/data` endpoint, which performs no LLM generation and returns
structured entities, relationships, chunks, and references; DeerFlow keeps the
chunks — the document text the selected mode already ranked as relevant — and
formats them as citation-numbered text, dropping the graph objects to stay
compact and keep the citation shape shared with the RAGFlow provider. `mode`
selects the retrieval strategy (`naive`, `local`, `global`, `hybrid`, or
`mix`; default `mix`, matching the LightRAG API's own `QueryRequest` default;
`bypass` is rejected because it skips the index entirely). `top_k` bounds the
entities retrieved in `local` mode or relationships in `global` mode, and the
optional `chunk_top_k` bounds the text chunks retrieved and kept after
reranking; both are capped at 1000 by the LightRAG server. Short queries that
fail LightRAG's minimum-length validation surface the server's readable
message. `max_chars_per_chunk` / `max_total_chars` bound the model-visible
output size. A chunk longer than `max_chars_per_chunk` is reduced to the
verbatim slice that covers the most query terms, marked with `…` on each elided
side, instead of to its head, because LightRAG's default chunk of 1200 tokens is
several times that budget. Without a matching term that fits the budget the head
is kept as before.

`api_key` is optional because LightRAG may run without authentication. Only
omit it for loopback or trusted-network deployments — a network-exposed
LightRAG must have authentication enabled, and then the key is sent as the
`X-API-Key` header and redacted from every model-visible error and from
server logs. Blank values are treated as unauthenticated. `base_url` must not
contain embedded username or password information, and for Docker or
Kubernetes it must be reachable from the Gateway container or Pod.

Internal identifiers (chunk IDs and the response-local reference IDs) are
never exposed to the Agent; citations use the operator-readable `file_path`.
This integration is retrieval-only. Document insertion, indexing, and graph
mutation remain in LightRAG and are not exposed as Agent tools or DeerFlow
APIs.

### Tool Groups

Organize tools into logical groups:

```yaml
tool_groups:
  - name: web          # Web browsing and search
  - name: file:read    # Read-only file operations
  - name: file:write   # Write file operations
  - name: bash         # Shell command execution
```

### Scheduler

The scheduled-task MVP adds a scheduler section to `config.yaml`:

```yaml
scheduler:
  enabled: false
  tool_enabled: false
  multi_instance: false
  poll_interval_seconds: 5
  lease_seconds: 120
  max_concurrent_runs: 3
  max_concurrent_runs_per_user: 2
  queue_timeout_seconds: 3600
  min_once_delay_seconds: 60
  recursion_limit: 1000
```

Notes:

- `enabled: false` keeps background polling off by default.
- `tool_enabled: false` keeps conversation schedule tools off. Set it together with `enabled: true` and restart Gateway to offer `schedule_task` in authorized interactive conversations and `stop_scheduled_task` to every scheduled run of a task, whether a chat or the tasks page created it (see "Create schedules in a conversation" in the README). A run can stop only its own task's schedule. Managing tasks from chat (create, update, resume, pause, delete, trial, notes) is interactive-only: a conversation manages the tasks created in it and, when it is a task's run conversation, that task; scheduled runs get only their own stop. The tools are offered only while this Gateway process's scheduler is running. With `tool_enabled` off, a task's stop condition is still sent to its runs, phrased so the run reports a met rule instead of calling a tool it does not have. Each launch reads `tool_enabled` from the live config, the same value that decides whether the run gets the tool, so the phrasing always matches.
- The tasks page and REST API have parity with conversations for the per-run goal (`goal_objective`), safety cap (`max_runs`, `end_at`) and stop condition (`stop_condition`, stored in its own column and appended to the run message only at launch). Resume computes the next run from now without a catch-up run and refuses a one-time task whose time passed; reactivating a task whose cap is used up returns `409 limits_exhausted` unless the same request (for example the optional Resume body `{"max_runs", "end_at"}`) renews or clears the cap. Goal-check failures neither count toward nor reset the three-miss automatic pause, and changing the goal, instructions or stop condition, or adding a note, starts a new count (Resume keeps it). Creating a task while this Gateway process's poller is not running returns `409 scheduler_not_running`; `/api/features` reports `scheduled_tasks.running`. See `backend/docs/API.md#scheduled-tasks`.
- `multi_instance: true` opts into lease-aware scheduler recovery across Gateway instances. It requires Postgres, `run_ownership.heartbeat_enabled: true`, and `run_events.backend: db`; otherwise startup fails fast. Leave it false for the default single-instance scheduler.
- `max_concurrent_runs` is a shared global execution cap in multi-instance mode. Waiting `queued` rows do not consume capacity; an atomic `queued` → `launching` claim counts `launching`/`running` rows under a Postgres advisory lock so concurrent Pods cannot exceed the cap.
- `max_concurrent_runs_per_user` (default `2`, `0` = off, at most 32) caps how many scheduled runs one task owner may have `launching`/`running` at a time, whatever started them (manual "run now" included). The effective cap is `min(max_concurrent_runs_per_user, max_concurrent_runs)`, so with the defaults one owner holds at most 2 of the 3 global slots and the third stays free for other owners. The check runs in the same atomic claim, under the same database-wide lock, as the global cap, so it holds across workers and Pods. A row rejected by either cap stays `queued`.
- The waiting queue is drained fairly whatever the per-owner cap: eligible rows are ranked within their owner and the drain batch takes every owner's oldest row before any owner's second one, so one owner's backlog cannot push another owner's run out of the batch. Owners already at their cap drop out of the batch before its size limit applies. Same-thread FIFO and the order within one owner (fewest launch attempts, then oldest) are unchanged; with a single owner the order is the same as before.
- `queue_timeout_seconds` limits how long a persisted occurrence may wait for capacity or a reused thread to become available. Expired occurrences are marked `failed`; queued rows otherwise survive Gateway restarts. With the per-owner cap on, an owner whose runs take longer than this can see its waiting runs expire: the run history then reads "Skipped: it waited too long for a free slot", and no chat event or IM notice is sent for it. Keep `queue_timeout_seconds` well above an owner's typical run length.
- A task definition is immutable while an occurrence is `queued`, `launching`, or `running`. This prevents a durable occurrence from mixing its admitted thread with a later prompt or schedule edit. Transitioning a task to paused or deleting it cancels a waiting row; PATCH and resume return a conflict until the active occurrence finishes or is cancelled.
- A manual trigger remains explicit even while the recurring schedule is paused: it may wait in the durable queue and run later, while the task itself stays paused. Transitioning an enabled task to paused still cancels its waiting occurrence atomically.
- Queue admission, PATCH/resume, pause, and delete serialize on the parent task row. Per-thread FIFO spans all active states, so an older `launching` or `running` occurrence blocks a newer queued occurrence on the same reused thread as well as an older `queued` occurrence.
- Multi-instance reconciliation uses the run ownership lease: a live peer run is preserved, an expired lease is atomically taken over before its scheduled row is interrupted, and a stale Pod cannot overwrite a newer Pod's parent-task bookkeeping.
- `max_run_seconds` limits the wall time of one scheduled run (300 to 86400). Unset by default, which means no limit. Past it the occurrence ends `failed` and its run is asked to stop.
- `synth_max_run_seconds` is the same limit for work that a scheduled task starts on a synth (300 to 86400). Unset by default, which means no limit: `max_run_seconds` does not apply to this work. Past it the work is asked to stop, and the occurrence ends when the work has. Work a person starts or resumes has no limit.
- `recursion_limit` is the LangGraph super-step cap for scheduler-launched runs and assignments (default 1000, matching the web UI's interactive budget). Values above `max_recursion_limit` (default 1000) are clamped. This field is read at dispatch, so a YAML edit applies to the next scheduled run or assignment without a Gateway restart.
- Poller fields (`enabled`, `multi_instance`, `poll_interval_seconds`, `lease_seconds`, `max_concurrent_runs`, `max_concurrent_runs_per_user`, `queue_timeout_seconds`, `min_once_delay_seconds`, `max_run_seconds`, `synth_max_run_seconds`) are restart-required; edits need a Gateway restart.
- **Upgrade note (behavior change):** one owner now runs at most 2 scheduled runs at a time by default (before, up to `max_concurrent_runs`). Set `scheduler.max_concurrent_runs_per_user: 0` to restore the old behavior; the drain stays fair to owners either way.
- **Upgrade note:** before upgrading a deployment with `GATEWAY_WORKERS > 1` and `scheduler.enabled: true`, either run the scheduler on exactly one Gateway worker or enable `scheduler.multi_instance: true` with shared Postgres, `run_ownership.heartbeat_enabled: true`, and `run_events.backend: db`. The startup gate now rejects the unsafe combination instead of allowing it to start silently.
- **Upgrade note:** in multi-instance mode, `max_concurrent_runs` is cluster-wide rather than per Pod and counts `launching`/`running` occurrences. Waiting `queued` rows remain outside the execution cap; capacity does not multiply with the replica count.
- **Upgrade note:** `scheduler.multi_instance` and its related scheduler, ownership, and run-event settings are startup-only. Restart all Gateway Pods together after changing them; a ConfigMap update without a coordinated restart leaves the running service on its previous mode.
- Multi-worker deployments (`GATEWAY_WORKERS > 1`) and declared multi-instance deployments (`deployment.multi_instance: true` / `DEER_FLOW_MULTI_INSTANCE=1`, see [Deployment topology](#deployment-topology-multi-instance)) must use the Postgres database backend, enable run ownership heartbeats, set `run_events.backend: db`, and use the Redis stream bridge. SQLite silently ignores row-level locks, while memory and JSONL run-event stores are process-local and cannot enforce singleton delivery receipts across workers; startup rejects these combinations. The process-local agentic browser tool group is incompatible with multiple Gateway workers; keep the Gateway to one worker process while `browser_navigate` is enabled — `GATEWAY_WORKERS=1`, plus `WEB_CONCURRENCY` unset or `1` on launches that pass uvicorn no worker count (`backend/Dockerfile`, `scripts/serve.sh`), where uvicorn takes the process count from it. Browser control also requires the backend `browser` extra (`cd backend && uv sync --extra browser && uv run playwright install chromium`); startup detects enabled browser config and fails fast when Playwright is missing, and `/api/features` reports `browser_control.enabled=false` until the runtime is available.
- The MVP supports thread reuse and fresh-thread-per-run execution modes.
- Create/update accept optional `assistant_id` (`lead_agent` by default, or an existing custom agent for the task owner).
- Create/update accept `once`, `cron`, and `interval`. Interval uses `schedule_spec.every_seconds` (UTC `now + N`, no missed-beat catch-up). N is at least `min_once_delay_seconds` (default 60) and at most 30 days.
- Manual trigger uses the same scheduled-task resource and run lifecycle.
- Scheduled task definitions and task-run history are persisted in the application database.
- With `channel_connections.enabled: true`, the scheduler sends IM notices ("scheduled task updates") to the task owner's connected identities. A delivery worker (same poll cadence as the scheduler) pushes them.
  - **Which apps:** only providers whose channel implements proactive push get notices; today those are WeCom, Feishu/Lark, WeChat and QQ (`proactive_notifications` in `app/channels/capabilities.py`, also returned by `GET /api/channels/providers`). Other providers get no outbox rows, and unsupported queued rows end as `failed` without retries.
  - **Optional group:** each task may select one additional owner-bound Feishu, QQ or WeCom group through the task form or `notification_group_connection_id` in REST. No group is selected automatically; personal delivery is retained. QQ/WeCom bindings take an owner-chosen group name; Feishu can read names with `im:chat:read`. A new private binding never authorizes an unbound group. [Group setup and delivery](IM_CHANNEL_CONNECTIONS.md#group-notifications).
  - **Events:** `run_completed`, `run_failed`, `run_unmet` (goal missed), `task_paused` (automatic pause after three missed goals), `task_stopped` (paused by the agent because its stop condition was met) and `task_finished` (all `max_runs` done or `end_at` reached).
  - **One message per occurrence:** when one occurrence produces several events, only the first of `task_stopped` > `task_paused` > `task_finished` > `run_failed` > `run_unmet` > `run_completed` is sent, and that message still says how the last run went ("The last run failed." / "didn't meet the goal"). A one-time task sends only its run's outcome, never a separate `task_finished`.
  - **Transactional:** notices are queued by the finalization observer in the same database transaction that records the outcome and are deduplicated per occurrence (or per end time for a task that ends between runs), so an occurrence finalized by crash or lease recovery notifies exactly once. Plain manual "run now" trials and interrupted runs stay silent; a trial that pauses or finishes the task still sends that notice. Occurrences that end without a finished run (launch error, queue timeout, interrupted by a restart) stay silent.
  - **Text:** the task title, what happened, a one-line result (the same run summary the tasks page shows, redacted, only when the agent replied) and "Open DeerFlow → Scheduled tasks for details." Notices carry no task, run or thread IDs, no timestamps and no links: most deployments run on localhost or a LAN, where a link would be dead on the phone that receives it.
  - **Language:** the owner's web UI language (the `locale` user preference, which the web app keeps in sync), else `channel_connections.notification_locale` (`en-US` or `zh-CN`, default `en-US`; startup-scoped). Auth-disabled installs always use the config value.
  - **Delivery:** channel/transport outages park rows without consuming the retry budget, for up to about a day; platform rejections exhaust ~15 minutes of counted retries then settle `failed`. The worker re-checks the binding right before sending: a target the owner has disconnected since enqueue is dropped as `failed`, never pushed.

### Run event timestamps

With `run_events.backend: db`, caller-supplied ISO 8601 event timestamps are
normalized to UTC before storage, preserving their instant when SQLite drops
timezone information. Timestamps without an offset are treated as UTC.

**Upgrade note:** Previously stored timestamps are not rewritten. If callers
supplied non-UTC offsets before this fix, existing SQLite `created_at` values
may represent the wrong instant. Upgrading does not correct those values;
the original offset cannot be recovered from the stored timestamp alone.

### Deployment topology (multi-instance)

```yaml
deployment:
  multi_instance: false
```

Notes:

- `GATEWAY_WORKERS` / `WEB_CONCURRENCY` only count the uvicorn workers of one process tree. A Kubernetes Deployment with `replicas > 1` runs one worker per Pod, so every Pod reports a single worker and the multi-worker startup gate stays inert — while each Pod's startup orphan reconciliation still writes the other Pods' lease-less runs off as crashed on every rolling update.
- Set `multi_instance: true` (or export `DEER_FLOW_MULTI_INSTANCE=1`, which lets deploy tooling such as a Helm chart set it from its replica count) on every instance that shares one database. Startup then enforces the same prerequisites as `GATEWAY_WORKERS > 1`: `database.backend: postgres`, `run_events.backend: db`, `run_ownership.heartbeat_enabled: true`, and a Redis stream bridge (`stream_bridge.type: redis` or `DEER_FLOW_STREAM_BRIDGE_REDIS_URL`). It refuses an explicit `sandbox.ownership.type: memory`, process-local browser tools, and `scheduler.enabled: true` without `scheduler.multi_instance: true`.
- `DEER_FLOW_MULTI_INSTANCE` treats blank, `0`, `false`, `no` and `off` as "not declared"; any other value declares a multi-instance deployment, so a typo fails closed.
- `GET /health/ready` pings the Redis stream bridge on every probe and answers 503 (`stream_bridge: unreachable`) while Redis is down, so the orchestrator drains that instance instead of routing it runs it cannot publish or stream; the memory bridge reports `not_configured`. When `sandbox.provisioner_url` is set, the body also carries the provisioner's `/health` verdict (`provisioner: ok|unreachable`), which never changes the status code because every instance shares one provisioner. That probe follows the sandbox clients' proxy policy: loopback, private, link-local and cluster-local provisioner addresses bypass `HTTP_PROXY`, external hosts keep the environment's proxy settings.
- `stream_bridge.legacy_end_scan_enabled` defaults to `true` for Redis: when the tail is not END, END publication scans all retained entries, including a normal run's first END. Cost grows with the retained entry count and total payload bytes inside atomic Lua, blocking other Redis clients; `queue_maxsize` bounds entries, not bytes. Stop every old writer and expire or remove every legacy replay buffer before setting this to `false` on all Gateways and restarting them. With `stream_ttl_seconds: 0`, remove those buffers explicitly. Disabled mode detects END only at the tail, so both data and END checks have constant cost relative to retained history; it cannot deduplicate an old mid-stream END. No performance ceiling is implied by the default entry cap.
- `stream_bridge.producer_lease_recovery_enabled` is a restart-required activation gate for recovering a terminal Redis stream whose producer died before publishing END. Keep it `false` during the binary rollout: upgraded writers already publish producer markers, while old writers do not. After every old Gateway has stopped and its runs have drained, set it to `true` on every instance and restart them together. Enabling it while an old worker may still finalize a run can make a new consumer mistake that untracked legacy producer for completed history.
- The declaration also drives the `agent_storage.backend: file` divergence warning, the inbound webhook dedupe warning, and the WeChat QR-login guard, which otherwise only look at the worker count.
- Login lockouts are not shared through the application database: `auth.local.lockout_store` (default `memory`) keeps the per-account lock and the per-source spray guard for `POST /api/v1/auth/login/local` in each Gateway process. Set it to `redis` on every instance so they enforce one lock per account, survive a restart and honour the administrator unlock; a Redis outage then fails the login path closed (503). The `login_throttle` table from migration `0035_login_throttle` stays in the schema so the migration chain is intact, but nothing reads it.
- IM chat-to-thread bindings are shared through the database too: with `database.backend: sqlite` or `postgres` the `ChannelManager` keeps the `channel_name:chat_id[:topic_id]` → thread mapping of unbound IM conversations in the `channel_thread_bindings` table (migration `0038_channel_thread_bindings`), so a conversation created on one instance continues on the same thread when its next message lands on another. On the first start after upgrading, an existing `{base_dir}/channels/store.json` is imported once — only into an empty table, with `INSERT … ON CONFLICT DO NOTHING` so concurrently starting instances cannot duplicate a binding — and renamed `store.json.migrated`; a populated table leaves the file untouched. `memory` keeps the per-process JSON file.
- With the default DeerMem backend, the declaration also warns when the derived SQLite retrieval index sits inside the shared `storage_path` (the default `{storage_path}/.retrieval`). Set `memory.backend_config.retrieval_index_path` to an instance-local directory (relative values resolve against `storage_path`): SQLite WAL is unsupported on network filesystems, and the index is rebuilt from the Markdown facts at startup and re-synced per user scope after a peer writes. DeerMem's extraction watermark lives in the shared `storage_path` too (`users/{user}/agents/{agent}/.metadata/watermarks.json`), so a thread whose next turn lands on another instance, or on a restarted one, does not send already-extracted turns to the memory LLM again.
- A declared multi-instance deployment that enables a feature storing credentials (`channel_connections.enabled: true`, or an enabled MCP server whose `oauth.grant_type` is `refresh_token`) also needs one shared `DEER_FLOW_CREDENTIALS_KEY`; see [Credentials encryption key](#credentials-encryption-key-deer_flow_credentials_key).
- IM channels: the gate refuses `channels.leader_lease.enabled: false` while a provider other than GitHub is enabled (under `channels.*`, or connectable from the web UI through `channel_connections.<provider>.enabled`), because every instance would otherwise open the platform connection with the same bot credentials. With `auto` (the default) or `true` the instances share each provider's connection through the `channel_leases` table; see [IM channel leader lease](#im-channel-leader-lease-channelsleader_lease).
- Restart-required: the gate runs once at startup. Restart all Gateway instances together after changing it.

#### Local two-Gateway harness

`scripts/dev_multi_instance.sh` (also `make dev-multi`, `make dev-multi-check`, `make dev-multi-down`) runs this topology on one machine, so cross-instance behavior can be checked without a cluster:

- Throwaway `postgres:17-alpine` and `redis:7-alpine` containers (`deerflow-mi-postgres`, `deerflow-mi-redis`) on `127.0.0.1:55432` and `127.0.0.1:56379`, Gateway A on `127.0.0.1:8001` and Gateway B on `127.0.0.1:8011` (8002 stays free for the provisioner). When nginx is installed, `http://localhost:2027` round-robins `/api` over both Gateways, names the Gateway that answered in an `X-DeerFlow-Upstream` response header, and forwards `/` to a frontend on port 3000 if you start one. Ports, container names and images are overridable; see `--help`.
- The generated `config.yaml` is your own `config.yaml` (otherwise `config.example.yaml`; `DEERFLOW_MI_BASE_CONFIG` picks another file) plus `deployment.multi_instance: true`, `database.backend: postgres`, `run_events.backend: db`, `run_ownership.heartbeat_enabled: true` and `stream_bridge.type: redis`. Settings the startup gate refuses are changed and reported: process-local browser tools are removed and an enabled scheduler gets `scheduler.multi_instance: true`. Enabled IM providers under both `channels.*` and the UI-connectable `channel_connections.*` are disabled so the harness never connects your bots unasked; `DEERFLOW_MI_KEEP_CHANNELS=1` keeps them, and the leader lease then gives each platform connection to one Gateway. The `channels.leader_lease` block and connection metadata stay unchanged.
- Everything the pair writes stays in the harness, never in your own deployment: any `checkpointer` section is removed (it would win over `database` for checkpoints and the Store), an explicit `sandbox.ownership` and a Redis `database.checkpoint_cache` point at the harness Redis (ownership timing settings are kept), a DeerMem `storage_path` (either spelling) and `blob_storage.backend_config.root` are dropped so their data lands in the harness home, and a local AIO sandbox gets a `container_prefix` derived from the state dir, so the harness never adopts or reaps sandbox containers it did not start. A non-DeerMem memory backend is used as configured, and the harness says so.
- Both processes share one `DEER_FLOW_HOME`, one copy of `extensions_config.json` (MCP and skill edits never reach your own file), and generated `AUTH_JWT_SECRET`, `DEER_FLOW_INTERNAL_AUTH_TOKEN` and `DEER_FLOW_CREDENTIALS_KEY` values. Each process keeps its own DeerMem `retrieval_index_path`, which the shared config reads from `$DEERFLOW_MI_RETRIEVAL_INDEX_PATH`.
- Gateway B starts only after A answers `/health`. Alembic migrations are serialized by an advisory lock, but the LangGraph checkpointer and store `setup()` that runs next is not, so two cold starts against an empty database could race.
- State lives in `.deer-flow/multi-instance/` (gitignored). `down` stops the Gateways and nginx, removes the containers together with their anonymous data volumes and deletes everything there except `logs/`. Each container is labelled with the state dir that created it, and only that state dir removes it: a harness started from another checkout or `DEERFLOW_MI_STATE_DIR` refuses to start rather than remove them (give it its own `DEERFLOW_MI_*_CONTAINER` names and ports). If `up` fails partway, everything it already started is torn down. Do not run `make dev` or `make stop` alongside the harness: both reclaim port 8001 and this checkout's Gateway processes.

```bash
scripts/dev_multi_instance.sh up             # containers, config, Gateway A, then B, then nginx
scripts/dev_multi_instance.sh check          # automated cross-instance checks (below)
scripts/dev_multi_instance.sh stop b --kill  # SIGKILL B to simulate a crash; `start b` brings it back
scripts/dev_multi_instance.sh logs a -f      # follow Gateway A; also b, nginx, or all (both Gateways and nginx)
scripts/dev_multi_instance.sh down
```

`check` signs in as a throwaway account it creates on first use (on a fresh database it becomes the first admin, which the skill toggle needs; the credentials are in `.deer-flow/multi-instance/check-user.json`) and verifies that:

- `GET /health/ready` reports `ready` and `stream_bridge: ok` on both Gateways;
- B accepts a session issued by A, and both accept the shared internal token while refusing a wrong one;
- a thread created on A is readable on B, and a file uploaded on A is listed on B, which serves identical bytes from `GET /api/threads/{id}/artifacts/{path}`;
- a public skill toggled with `PUT /api/skills/{name}` on A shows the new state on B within 30 s (the toggle is reverted afterwards);
- nginx reaches both Gateways;
- a run created on A can be joined on B and resumed on A from a `Last-Event-ID`. With no model configured the run fails before any LLM call. A provider model requires `check --with-llm`. Each stream read has a time budget that heartbeats do not extend.
- with `up --smoke-model`, the local fixture model confirms the two URLs reach different Gateway processes and blocks a run on A. The check sends an interrupt to B, verifies `interrupted` on both Gateways and a terminal marker in Redis, then compares the SSE replay from B with the stream from A. Smoke mode sets the test run lease to 30 seconds so the owner checks for cancellation every 10 seconds. The checks explicitly select the fixture model without provider fallback. If the harness offers any other model, such as one from a saved model catalog or a company model key, the deterministic check skips. Run `scripts/dev_multi_instance.sh check` after startup.

These still need a manual pass:

- stop B with `stop b --kill` while A has an active run: A's run must not turn `error`;
- change an MCP filesystem server's args on A: B's local-bash allowlist follows;
- edit a skill on A: B's system-prompt skills section changes within 30 s;
- with `DEERFLOW_MI_KEEP_CHANNELS=1` and test bots configured: only one Gateway connects each platform (`GET /api/channels/` reports the same `leader` on both, Telegram logs no `409`, Discord answers once), `stop <leader> --kill` hands each provider to the other Gateway within `lease_seconds + grace_seconds` plus one renewal interval (50 s with the defaults), a plain `stop <leader>` hands them over on the other Gateway's next tick, and credentials saved or a disconnect made with `POST` / `DELETE /api/channels/{provider}/runtime-config` on the non-holder reach the holder within one renewal interval.

### IM channel leader lease (`channels.leader_lease`)

```yaml
channels:
  leader_lease:
    enabled: auto      # auto | true | false
    lease_seconds: 30
    grace_seconds: 10
```

Every IM channel except GitHub connects outbound to its platform (Telegram long polling, Discord / Slack / Feishu / DingTalk WebSockets). With more than one Gateway instance each one would open that connection with the same bot credentials: Telegram rejects the second poller with `409 Conflict`, Discord delivers every message to every session so the user is answered twice, and the per-process `ChannelManager` state (the `/model` cache, GitHub follow-up buffers) diverges. The leader lease arbitrates this: the `channel_leases` table (migration `0042_channel_leases`) holds one row per provider, and only the instance holding a provider's row opens that provider's platform connection. The `ChannelManager`, the message bus and GitHub webhooks keep running on every instance.

- `enabled: auto` (default) follows the multi-process signal: on with `GATEWAY_WORKERS` / `WEB_CONCURRENCY > 1`, `deployment.multi_instance: true` or `DEER_FLOW_MULTI_INSTANCE=1`, off on a single instance, which then never writes lease rows and behaves as before. `true` always turns it on and needs `database.backend: sqlite` or `postgres` (a single instance with `memory` and an arbitrated channel enabled refuses to start); `false` never does, and the multi-process startup gate refuses `false` while an IM channel other than GitHub is enabled.
- `lease_seconds` (≥ 3, default 30) is how long a held lease stays valid without renewal; the holder renews every `lease_seconds // 3` seconds. `grace_seconds` (≥ 0, default 10) is the extra time after expiry before a peer may take the lease, absorbing a slow renewal. Worst-case failover after a crash is `lease_seconds + grace_seconds` plus one renewal interval; a cleanly stopped holder releases its leases, so a peer takes over on its next tick.
- Ownership is decided against the **database clock** inside each SQL statement (an expired lease changes hands only once it has been expired for `grace_seconds`, and every acquisition bumps a fencing `epoch`), so clock skew between hosts cannot hand a provider to two instances. The holder fails closed on its own monotonic clock: when a renewal is rejected, or cannot be confirmed for long enough that the next renewal would come too late, it stops the transport first — at least `grace_seconds` before a peer is allowed to connect.
- Every instance tries to take every free lease of a provider it has enabled, so providers spread across instances by whoever starts first. A holder whose transport fails to start keeps the lease and retries with backoff (up to 5 minutes); a transport that cannot be stopped within its bounded teardown keeps its lease until it expires rather than invite a second connection.
- `GET /api/channels/` reports, per arbitrated provider, `leader` (the holder's instance id, the RunManager worker id `hostname:uuid`) and `leader_here`, and `running` reflects the holder's transport on every instance, so `GET /api/channels/providers` and `POST /api/channels/{provider}/connect` behave the same wherever the load balancer sends them. `POST /api/channels/{name}/restart` on a non-holder answers `success: false` and names the holder. Scheduled-task IM notifications are claimed only by the holder of their provider.
- Runtime channel configuration crosses instances: `POST` / `DELETE /api/channels/{provider}/runtime-config` writes the provider's row in the shared `channel_runtime_configs` table (migration `0044_channel_runtime_configs`, encrypted with [`DEER_FLOW_CREDENTIALS_KEY`](#credentials-encryption-key-deer_flow_credentials_key)) and bumps its `version`. Every instance compares those versions on each renewal tick, so credentials saved or a disconnect made on any instance reach the holder within one renewal interval: it restarts the transport with the new credentials (or starts it, if a start on the old ones had failed), or stops it and releases the lease. A save served by a non-holder answers before the holder has tried the credentials; a failed restart shows as `running: false` and retries with the usual backoff. An instance taking a lease over reads the provider's current config, a disconnect included, before connecting.
- The block is validated on every topology: an unknown key, a non-mapping value, `enabled` outside `auto | true | false`, `lease_seconds < 3` or `grace_seconds < 0` stop startup with the dotted path in the message.
- Restart-required (`channels.leader_lease` in the reload-boundary registry): the gate evaluates it once and `ChannelService` captures it at construction. Change it on every instance and restart them together.
- Known limits: a leader change loses the IM replies in flight on the old holder. The runs themselves continue on the Gateway executing them (channel runs are created with `on_disconnect: continue`) and their thread state is persisted, so the answer stays readable in the web UI, but the transport-local state that would deliver it (a Telegram placeholder message, a Feishu running card, a DingTalk replier) is gone with the old holder; a run executing on the instance that died is recovered as an error like any run of a dead worker.
- A provider redelivery that reaches an instance after the 10-minute inbound dedupe window, or while the shared dedupe store is unavailable, does not run the turn again: IM run requests carry an `Idempotency-Key` derived from the message, so the Gateway returns the run it already admitted. First messages racing on two instances converge on one thread. See [Duplicate and late deliveries](IM_CHANNEL_CONNECTIONS.md#duplicate-and-late-deliveries).

### Credentials encryption key (`DEER_FLOW_CREDENTIALS_KEY`)

DeerFlow encrypts credentials it stores at rest (today: per-connection IM channel credentials in the `channel_credentials` table, the IM bot credentials an admin enters in the web UI, in `channel_runtime_configs`, the tokens of a provider's Slack app that are waiting for an answer or to be given back, in `channel_app_tokens`, and the rotating tokens of MCP servers using the OAuth `refresh_token` grant, in `mcp_oauth_tokens` — see [MCP_SERVER.md](MCP_SERVER.md#refresh-token-rotation-across-restarts-and-replicas)) with a deployment key read **only** from the environment — there is no `config.yaml` key, and it is never derived from `AUTH_JWT_SECRET`.

```bash
# Generate a key (urlsafe base64 of 32 random bytes, a Fernet key):
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
export DEER_FLOW_CREDENTIALS_KEY=<key>
```

- **Rotation:** the value may be a comma-separated list. The first key encrypts new values; every listed key decrypts. Prepend the new key (`new,old`), restart, and keep the old key listed until the values it encrypted have been rewritten. Stored values carry a `fernet:v2:` prefix; `fernet:v1:` values written by earlier builds stay readable under the same key.
- **Single instance:** when the variable is unset or blank, the Gateway generates `{DEER_FLOW_HOME}/.credentials_key` (mode `0600`) on first use and reuses it. The file is created exclusively, so uvicorn workers sharing the runtime home converge on one key. It is only created when a feature that stores credentials is enabled.
- **Multi-instance:** instances that do not share a runtime home would each generate their own file and could not decrypt what their peers stored. Startup therefore refuses a declared multi-instance deployment (`deployment.multi_instance: true` / `DEER_FLOW_MULTI_INSTANCE=1`) that enables `channel_connections`, or an MCP server with a `refresh_token` OAuth block, without the variable. Personal MCP OAuth connections are saved at runtime, after that check, so set the variable whenever multi-instance users may get one. Multiple workers of one process tree (`GATEWAY_WORKERS > 1` without the declaration) share the file and are not refused. Deployments that store no credentials keep booting without a key.
- **Malformed keys** (wrong length, standard rather than urlsafe base64, any bad entry in the list) stop startup with an error that never repeats the key material.
- **Backup:** losing the key makes every stored credential unreadable. Unreadable values are treated as missing (logged), never as a crash — Slack, for example, falls back to the deployment bot token, and a bot configured from the web UI reads as not configured until its credentials are saved again. If no key can be loaded at all (an unreadable key file), saving bot credentials from the web UI answers `503` instead of storing them in plaintext.
- **Deployment tooling:** the Helm chart generates the key into its app Secret and preserves it across upgrades; `make up` (`scripts/deploy.sh`) honors a shell or `.env` value and otherwise generates and persists `$DEER_FLOW_HOME/.credentials_key` — the same file the Gateway would generate, so whichever side created it first wins.
- The persisted `.jwt_secret` (used when `AUTH_JWT_SECRET` is unset) is created the same exclusive way, so replicas cold-starting on a shared volume no longer keep different session-signing secrets.

### Agent Storage

Custom agent **definitions** (`config.yaml` + `SOUL.md`) are stored per-user on
local disk by default. This is separate from the `database` backend (which holds
run/thread/event data) and from agent memory.

```yaml
agent_storage:
  backend: file   # file (default) | db
```

- `backend: file` — the historical layout under `{base_dir}/users/{user_id}/agents/`. Single-node by construction: an agent created on one node is not visible to other nodes without a shared mount.
- `backend: db` — one row per agent in the shared SQL persistence layer (a new `agents` table), so every node in a multi-instance deployment sees the same agents. Requires `database.backend` to be `sqlite` or `postgres`; the Gateway **fails fast at startup** if it is `memory` (a per-process database cannot share definitions).
- `agent_storage` is restart-required (the backend is captured at Gateway lifespan startup).
- In a multi-worker Postgres deployment (`GATEWAY_WORKERS > 1`), leaving `agent_storage.backend: file` logs a startup warning — agents written to one node's local disk are invisible to the others, which is exactly the divergence the `db` backend fixes.

Managed subagents also follow this backend selection. With `file`, their directory
must support hard links: creation atomically publishes a fully written temporary
file without replacing an existing name. Workers sharing that directory therefore
return one HTTP 201 and one HTTP 409 for concurrent same-name creates. Other
filesystem errors propagate rather than falling back to an overwrite.
Gateway startup probes hard-link creation once per worker in that directory,
off the event loop, and logs a warning if the probe fails. Startup continues;
use a volume with working hard links or migrate to `backend: db` before creating
managed subagents on an incompatible volume. Probe files are removed afterward.

Migrating an existing install from `file` to `db`:

Run from the repository root using the backend's `uv` environment. The importer
depends on the installed workspace packages; using a system `python` without
an activated backend environment can fail with `ModuleNotFoundError: deerflow`.
Complete the [backend installation](../../CONTRIBUTING.md#option-2-local-development)
first, including the `postgres` extra when applicable. Use the same exported
configuration and runtime selectors as the running Gateway, such as
`DEER_FLOW_CONFIG_PATH` and `DEER_FLOW_HOME`. `--project backend` selects the
environment without changing the working directory, so relative paths keep
their meaning; `--no-sync` preserves installed extras.

```bash
uv run --no-sync --project backend python backend/scripts/migrate_agents_to_db.py --dry-run  # preview without writing
uv run --no-sync --project backend python backend/scripts/migrate_agents_to_db.py            # copy on-disk agents into the db
```

The importer is idempotent (already-present agents are skipped) and leaves the source files untouched, so reverting `agent_storage.backend` to `file` is a clean rollback. Agent *memory* (`memory.json`) is unaffected by this switch.

With `backend: db`, retained legacy files do not block HTTP or `update_agent`
updates to the imported SQL definitions. With `backend: file`, shared legacy
agents still require the user-isolation migration before they can be updated.

### Tools

Configure specific tools available to the agent:

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.tavily.tools:web_search_tool
    max_results: 5
    include_domains:             # Optional: limit search sources to these domains
      - docs.python.org
      - developer.mozilla.org
    exclude_domains: []         # Optional: domains to exclude from search results
    # api_key: $TAVILY_API_KEY  # Optional
```

Tavily search and fetch initialize their HTTPS clients on a worker thread so TLS trust loading does not block other agent runs. A tool cancelled during initialization closes its client before returning without sending a request.

For Tavily, `include_domains` and `exclude_domains` are deployment-only options
read from the `web_search` tool entry and passed directly to `TavilyClient.search`.
For a non-empty `include_domains`, DeerFlow also sends `include_domains_mode: filter`
so Tavily restricts results to those domains rather than merely boosting them.
Either list may be configured independently. Omitted options are not added to the SDK
call; explicit empty lists are forwarded as `[]`, meaning no inclusion restriction
or no excluded domains, respectively. No `include_domains_mode` is sent for an
empty or omitted `include_domains`. These filters compose with `max_results`
and the model's optional `time_range`. The model-visible arguments remain `query`
and `time_range`; the filters do not apply to `web_fetch` or other search providers.

#### Search and fetch failures and call limits

Tool assembly (`get_available_tools`) wraps every configured tool named
`web_search`, `image_search` or `web_fetch` in one guard
(`deerflow/community/search_guard.py`), whichever provider module serves it. A
provider added later is held to the same rule without a change to it, provided it
is written as a function tool: a tool class with its own `_run`/`_arun` has nothing
to wrap, and is left as it is with a warning when the tools are assembled. The
provider's own code does not hold the rule.

**What the AI reads on a failure.** A failure is any of these: the company refuses
the key, a limit is reached, its server fails, it does not answer, its reply cannot
be read, the entry is misconfigured (no key, an invalid domain filter, a refused
backend address), or the tool raises anything at all. In every case the AI reads
one fixed sentence and nothing else:

- `web_search`: "Web search is unavailable right now: the search service did not
  answer. Do not retry it this turn. Answer from what you already know, and tell
  the person clearly that you could not check the web for this."
- `image_search`: "Image search is unavailable right now: the search service did
  not answer. Do not retry it this turn. Continue without reference images, and
  tell the person you could not look any up."
- `web_fetch`: "The page could not be read right now: the reading service did not
  answer. Do not retry it this turn. Answer from what you already have, and tell
  the person clearly that you could not read the page."

Nothing from the company reaches the AI: no company text, status text, account
detail or exception text. A tool with `response_format="content_and_artifact"`
(Jina, Browserless) is judged by its content, and on a failure answers the
sentence with no artifact.

**What the Gateway logs.** One `ERROR` line per failure, from the logger
`deerflow.community.search_guard`:

```text
web_search (serper) failed: refused 401
web_search (SearXNG) failed: no_answer; sources: google cse: access denied
```

The form is `<tool> (<label>) failed: <kind>[ <status or code>][; sources: <name>: <reason>, …]`.
The label is the provider's module (`serper`, `tavily`, …), or `SearXNG` for the
built-in search. The kind is one of:

- `refused`: the company refuses the key (HTTP 401 or 403).
- `limit`: a limit is reached (HTTP 402, 429 or 432; for Tavily also 433).
- `server`: the company's server fails (any other HTTP error status).
- `unreadable`: the reply cannot be read, or is in no shape a search returns.
- `no_answer`: no reply came, or the call passed its limit.
- `misconfigured`: the entry is at fault. The status is the field name, such as
  `api_key`, `base_url`, `include_domains/exclude_domains` or
  `base_url/network_isolation_confirmed`.
- `error`: the tool raised something else. The status is the exception class.

The status is a number such as 401, 429 or 503, or the company's own code, such as
Tencent's `AuthFailure.SignatureFailure`. The line never carries the question, the
company's text or a key, and providers no longer log their own failures.

**Nothing found is not a failure.** It is the tool's own empty shape: `[]`, or
`{"query": …, "total_results": 0, "results": []}` for Serper, Brave, Serply and
Tencent Cloud WSA. It never has an `error` key. The provider `No results found`,
`No images found` and `No safe image URLs found` errors are gone for the ten
converted searches: Serper, Brave, Tavily, GroundRoute, Exa, Firecrawl, fastCRW,
Serply, Tencent Cloud WSA and the built-in SearXNG.

**What counts as a reply.** A search reply is a JSON list of objects, or a JSON
object with a `results` list and no `error` key. A fetch reply is non-empty text or
a typed outcome. Anything else is a failure. A provider that has not been
converted (Sofya, You.com, Webz, InfoQuest, Jina search, SpecStream and DeepSeek,
or one outside the bundle) keeps its own replies, such as
`{"error": "No results found"}` or a format-error JSON, but a search that answers
one now reaches the AI as the sentence above. A fetch that answers non-empty text, such as
its own `Error: ...` string, still shows that text. An empty reply, an exception or
a passed deadline reads as the sentence.

**Page failures of a fetch** (the page refuses, does not exist, or has no readable
text) are the page's, not the service's. The AI reads the usual refusal,
`Error: could not fetch <url>: <reason>. Use another source…`, with the reason in
fixed words and never the company's text.

**The built-in search (SearXNG).** When a search returns no results, the outcome
depends on page 1's `unresponsive_engines` and on the instance's engine list for
that category, read from its `/config` and cached for five minutes. If some
sources did not answer, the reply is `{"results": [], "note": ...}`; the note says
that finding nothing here does not show that nothing exists, and that the search
was incomplete. If no source of that category answered, the search failed and the
log line is the one above, with each silent source and its reason. If the engine
list cannot be read, the search counts as having some sources silent, never as a
failure. Results are results, whichever sources were silent. A malformed reply is
a failure (`unreadable`), not an error JSON.

**Call limits.** Every guarded call runs under a limit and is cancelled when it
passes: 20 seconds for `web_search` and `image_search`, the provider's own retries
included, and 60 seconds for `web_fetch`. The `timeout` field of the tool's entry
(seconds, from 1 to 120) replaces the default for that tool:

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.serper.tools:web_search_tool
    timeout: 30
```

A `timeout` outside 1–120, or one that is not a number, on a `web_search`,
`image_search` or `web_fetch` entry stops the configuration from loading, so the
Gateway does not start. The error names the `tools` entry and the rule
(`timeout must be from 1 to 120 seconds` or `must be a number of seconds`), never
the entry's values, which hold keys. A `timeout` on any other tool keeps its own
meaning. A provider's own timeouts and retries run inside the limit and cannot
extend it; raise `timeout` when a slow provider needs more.

The bundled searches use asynchronous clients, so cancelling a call ends it and
closes its connection: Serper, Brave, Serply and Tencent Cloud WSA use
`httpx.AsyncClient`, Exa uses `AsyncExa` and fastCRW uses `AsyncFirecrawlApp`. A
blocking client added later cannot be ended from outside: the limit answers the AI,
but the client's thread runs on until the client stops. The default fetch
(`direct_fetch`) uses its `timeout` as both the site's deadline and the call's
limit; the site's deadline falls half a second inside the limit, so a slow site is
still reported as "this site did not answer in time".

#### Hosted reader URLs

GroundRoute, InfoQuest, Jina, Sofya, SpecStream, Tavily, Unbrowse and the
official Exa API accept absolute HTTP(S) URLs for `web_fetch`. The tool checks
the URL locally before contacting the reader.
Malformed URLs, embedded user credentials, local hostnames such as `localhost`,
known metadata hosts and non-public IP literals return a tool error.
The reader receives an accepted URL exactly as supplied, including encoded paths
and repeated query parameters such as `tag[]=api&tag[]=guides`. The reader
resolves the hostname in its own network.

#### Jina fetch retries

Jina's `web_fetch` keeps one attempt by default. Configure retries on its existing
`tools` entry; model-facing arguments remain unchanged:

```yaml
tools:
  - name: web_fetch
    group: web
    use: deerflow.community.jina_ai.tools:web_fetch_tool
    timeout: 10
    max_chars: 4096             # Output cap in characters; default 4096 (positive integer)
    max_retries: 2              # Additional attempts; default 0 (disabled)
    retry_budget_seconds: 30   # Total request + backoff budget; default 30
```

`max_chars` sets the character cap for extracted Markdown (default `4096`); cut
pages append a truncation note. Invalid values fall back to `4096`. When raw
HTML exhibits dynamic-page signals (JS-only shells, interactive canvases/charts,
or substantive embedded iframes), `web_fetch` also appends a concise escalation
note and attaches structured `deerflow_fetch_signals` metadata without spawning
a browser implicitly.

`max_retries` must be a non-negative integer and `retry_budget_seconds` a finite,
positive number (YAML numbers, not strings or booleans). Invalid values return an
`Error:` without sending a request. The budget applies only when retries are enabled,
starts before HTTP client creation, and covers all attempts and waits. Each HTTP
request timeout is capped by the remaining budget; the outer deadline also bounds
responses that keep delivering data. The existing `timeout` sets Jina's
`X-Timeout` header and the per-request HTTP timeout limit. It is also the limit for
the whole `web_fetch` call, retries and waits included (60 seconds when unset; see
[call limits](#search-and-fetch-failures-and-call-limits)), so Jina is asked to wait
2 seconds less than it, whole seconds and never under half of it (`timeout: 10`
sends `X-Timeout: 8`), for its answer to come back within the limit. Give it room,
up to 120, when retries are enabled.

HTTP 502/503/504 and HTTPX connection-establishment errors (`ConnectError`,
`ConnectTimeout`) are retryable. HTTP 429 is retried **only** with a valid
`Retry-After` header; missing or malformed hints leave it terminal. HTTP 503
uses the same hints, falling back to local backoff when they are absent or invalid.
Authentication, payment/credit and other statuses remain terminal even with hints;
error-body prose never enables retries. Empty successful responses, read/write
timeouts and arbitrary exceptions are not retried.

When Jina returns a terminal HTTP error, `web_fetch` passes its status code to
the harness for error classification. On HTTP 401, the tool result points to
`JINA_API_KEY` and advises the agent to use another available source or report
the fetch limitation.

`Retry-After` accepts non-negative ASCII integer seconds or an HTTP-date
(including obsolete HTTP date forms); past dates mean a zero server floor.
Signed/fractional delays and non-HTTP dates are invalid. Local backoff ceilings
start at 0.5 seconds, double to 1 and 2, then stay at 4. Each wait caps the local
ceiling by the remaining budget and samples a uniform factor from 0.5 to 1.0.
The actual wait is the greater of that local pacing and the server floor. A
server floor is never reduced by jitter or the 4-second local ceiling. If the
hinted wait equals or exceeds the remaining budget (including enormous valid
integers), the last HTTP status error is returned without another request.
Dates use wall time to compute a delay; requests and waits share one monotonic
deadline. Each attempt uses only its own hint.

Offline mocked regressions cover these policies; they do not establish that
Jina's hosted service always supplies recovery hints. No paid-provider testing
is required to enable this option.
Cancellation propagates during requests and waits. This stops local work; it
cannot cancel work already started by Jina. Enabling retries can send up to `1 + max_retries` upstream requests
and incur additional cost. Successful content and final `Error:` results retain
the existing contract.

#### Jina request admission

On the Jina `web_fetch` tool entry, `request_admission` is omitted/null by default
(disabled). To enable it, supply all three fields as YAML numbers:

```yaml
request_admission:
  max_concurrent_requests: 3
  max_queue_size: 32
  max_wait_seconds: 10
```

These are example values, not recommended or measured optimal limits. Concurrency
must be a positive integer, queue capacity a nonnegative integer (zero rejects
whenever all permits are held), and wait a finite positive number. Booleans,
strings, missing/unknown fields and malformed values return `Error:` before client
creation. The public tool arguments remain unchanged.

Before the first enabled call, omitted/null settings bypass admission and do not
initialize a policy. The first enabled call freezes one policy for the process.
After that, identical and omitted/null settings reuse it, so a live config reload
cannot silently bypass the active cap; conflicts return `restart required`.
Restart to change or disable enabled settings. Lead/subagents, client instances,
threads and event loops share the enabled budget. Each worker process or replica
has its own budget; this is neither a distributed quota nor a per-user/account
limit, and it does not control requests per minute.

Each physical attempt holds a permit through response consumption and response
stream close, including errors and cancellation. One HTTP client is reused across
the logical crawl's retries; closing its idle connection pool happens after the
final attempt and does not hold an attempt permit. Enabled admission streams even
without a byte cap, preserving complete text and charset decoding. Response cleanup
drains before release, so cancellation or a retry deadline may take longer to return
if local close is slow; cancellation still wins if cleanup also fails. This cannot
stop work already running remotely. Readability extraction and retry backoff hold no
permit. Every retry joins admission again. Existing retry eligibility, Retry-After
floors and decoded response byte caps apply.

Waiting is bounded FIFO: full queues return terminal local
`Error: Local Jina request admission rejected: queue full` without HTTP dispatch.
Expired waits return `Error: Local Jina request admission rejected: wait expired`.
Neither is described as a provider/network failure, fabricates a provider 429, or
triggers a retry. Cancellation removes queued tickets. Waiting consumes the original
retry budget when retries are enabled; the earlier of that deadline and
`max_wait_seconds` applies and is checked again at dispatch. With retries disabled,
only queue wait is bounded by admission, and the existing HTTP timeout semantics
still apply.

#### Jina crawl diagnostics

Set `log_level: debug` in root `config.yaml` and restart the Gateway to enable
`deerflow.community.jina_ai.jina_client` completion summaries. INFO emits no new
summary. Each logical crawl emits one `Jina crawl completed` message containing:

- `outcome`: `success`, `error`, or `cancelled`.
- `reason`: `success`, `empty_response`, `response_limit`, `invalid_configuration`,
  `nonretryable_http`, `attempt_exhaustion`, `retry_after_unfit`,
  `budget_exhaustion`, `request_failure`, or `cancellation`.
- `attempts`: calls started at HTTPX's POST/stream API, including failed connections;
  zero for rejected settings. This does not prove remote delivery.
- `elapsed_seconds`: monotonic duration through completion/cleanup.
- `backoff_seconds`: measured time awaiting retry sleep, including a partially
  cancelled wait, rather than the planned delay. Neither duration estimates
  provider latency or cost.

Fields remain in the message in plain and enhanced JSON logging. Existing
`logging.enhance` trace filtering supplies the inherited request trace ID when
enabled; no new ID is created. Concurrent crawls keep independent counters but
may share a request trace. Summaries contain no URL, credentials, response body,
headers, or exception text. Existing error logs and return values are unchanged.
Emission is best effort if a logging handler fails. These provider-local records
explain internal retry decisions; they do not replace tracing or tool results.

#### Jina response byte budget

On the same Jina `web_fetch` tool entry, optionally set `max_response_bytes: 1048576`
(for example, 1 MiB). This uses existing tool configuration extras; no model-facing
argument is added. Omitted or `null` preserves the buffered default unless request
admission is enabled. An enabled
value must be a positive integer; booleans, strings, fractions, zero and negative
values return `Error:` before HTTP client creation or network activity.

Enabled fetches stream and count actual content-decoded bytes (after decompression,
before text decoding), ignoring `Content-Length`. Exactly the limit is accepted.
The first chunk exceeding it stops consumption and closes the response, returning
an explicit size `Error:` without body content, partial success or readability
extraction. The tool result retains the received HTTP status. Oversize responses
are terminal for all statuses, including 502/503/504. Each retry response has its
own counter within the existing shared time budget. Streams close on success,
errors, cancellation and read failures. Responses within the limit retain charset
decoding and existing status/retry handling.

This limits response retention/consumption, not wire-byte bandwidth or allocations
inside HTTPX's decompressor; it is not a hard process-memory bound. The final
Markdown truncation at 4096 characters is unchanged and independent of this option.

Serper `web_search` also accepts the optional model argument
`time_range: "day" | "week" | "month" | "year"`. For example,
`{"query": "Python releases", "time_range": "week"}` sends `tbs: "qdr:w"`
to Serper. Omitting `time_range` or passing `null` omits the recency constraint from the
search request. This option does not change Serper `image_search`.

#### Serper retries

Both Serper `web_search` and `image_search` accept these operator-only settings
in their respective `tools` entries (the model-facing arguments are unchanged):

```yaml
max_retries: 0             # Default off; integer 0–3 extra requests
retry_budget_seconds: 30   # Default 30; finite number >0 and <=300
```

Set `max_retries: 1` to enable recovery. Booleans, strings, nulls, out-of-range
values, and non-finite budgets fail the call before HTTP (`misconfigured
max_retries` or `misconfigured retry_budget_seconds` in the log). The three-retry cap limits additional quota/cost; the 300-second budget
cap limits scheduling waits. No billing or idempotency guarantee is claimed.

Only connection establishment failures (`ConnectError`/`ConnectTimeout`) and
HTTP 502/503/504 are retried. HTTP 429 requires a valid `Retry-After` hint.
Authentication errors, other statuses, read/write timeouts, malformed successful
JSON and tool/result-processing failures are never retried.

Backoff uses equal jitter: 0.25–0.5, 0.5–1, then 1–2 seconds. Valid nonnegative
integer seconds or HTTP-date `Retry-After` hints on 429/503 set a minimum wait
(past dates mean zero). HTTP dates include asctime and RFC 850 forms; RFC 850
two-digit years resolve to the most recent matching year no more than 50 years
in the future. Invalid hints leave 503 on local backoff;
429 stays terminal. A hint or backoff that reaches/exceeds the remaining budget
ends the call with the last failure, without another request or a shortened wait.
That stop writes no log line of its own; the failure is logged once, by the
search guard.

One monotonic scheduling deadline starts before client creation, counting elapsed
requests and waits; it is checked before waiting and again before a retry.
It does **not** interrupt an active request. The client is asynchronous, and the
whole call, retries included, runs under the
[call limit](#search-and-fetch-failures-and-call-limits) (20 seconds, or the
entry's `timeout`), which cancels an active request and closes its connection.
That limit is the end-to-end bound; the retry budget can only shorten it. HTTPX's
unchanged 30-second timeout still applies per network phase inside it. The
initial request is always allowed. Payload, API key, domain restrictions and time
range stay identical across attempts. No refill, cache, global limiter or
model-level retry is added.

#### Serper endpoints

To use a Serper-compatible provider for web and image search, set
`SERPER_BASE_URL` to its base URL without `/search` or `/images`, and set
`SERPER_API_KEY` to that provider's key. The default base URL is
`https://google.serper.dev`.

Each Serper tool can override the environment independently in `config.yaml`:

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.serper.tools:web_search_tool
    base_url: https://proxy.example/api
    api_key: $SEARCH_PROVIDER_API_KEY
  - name: image_search
    group: web
    use: deerflow.community.serper.tools:image_search_tool
    base_url: https://images.example/api
    api_key: $IMAGE_PROVIDER_API_KEY
```

A non-empty string `base_url` in the requested tool's entry takes precedence
over `SERPER_BASE_URL`. Missing, non-string or whitespace-only tool values fall
back to the environment. An unset, empty or whitespace-only environment value
keeps the default endpoint. Leading/trailing whitespace and trailing slashes
are removed before appending `/search` or `/images`. A tool's `api_key` similarly
overrides `SERPER_API_KEY`; neither tool inherits the other's endpoint or key.
Both settings are read from the same captured tool configuration, so a hot
reload cannot pair the old provider's endpoint with the new provider's key.

Overrides must be absolute `http://` or `https://` URLs with a host and valid
port. Query strings and fragments (including empty `?`/`#` markers) are rejected
before HTTP. An invalid override fails the call, logged as `misconfigured
base_url` without the configured value; it does not fall back to another host.

These are operator-controlled settings, not model-supplied arguments. Choose a
trusted provider: the key is sent to the configured host in the `X-API-KEY`
header, never in a query parameter. Endpoint configuration does not change the
existing validation of returned image URLs or web source filters. The endpoint
is resolved once before transport so it can remain constant across retry attempts.
Override debug diagnostics show the effective endpoint without URL credentials,
query or fragment; result-URL guards do not restrict the operator's API host.

#### Exa endpoints

To use an Exa-compatible provider for the Exa `web_search` and `web_fetch`
tools, set `EXA_BASE_URL` to its base URL (without `/search` or `/contents`)
and `EXA_API_KEY` to that provider's key. Each tool entry can instead set its
own `base_url`; a non-blank string there takes precedence over `EXA_BASE_URL`.
When neither is set, the SDK default `https://api.exa.ai` is used.

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.exa.tools:web_search_tool
    base_url: https://exa-compatible.example
    api_key: $EXA_COMPATIBLE_API_KEY
```

Overrides must be absolute `http://` or `https://` URLs with a host and valid
port, without a query string or fragment. Surrounding whitespace and trailing
slashes are removed. An invalid override fails the call, logged as
`misconfigured base_url` without the configured value; it does not fall back to
another host. The key is sent to the configured host in the `x-api-key` header.

The endpoint fetches pages for `web_fetch` in its own network, so `web_fetch`
screens a configured base URL like the other delegated fetch backends: a host
that resolves to a loopback, private or unverifiable address is refused unless
the tool entry sets `network_isolation_confirmed: true`. A refused backend fails
the call, logged as `misconfigured base_url/network_isolation_confirmed`.

#### DuckDuckGo source filters

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.ddg_search.tools:web_search_tool
    max_results: 5
    include_domains: [docs.python.org, developer.mozilla.org]
    exclude_domains: [ads.example.com]
```

The DDG `web_search` entry accepts optional deployment-level `include_domains`
and `exclude_domains`. Each list accepts at most 10 entries before
deduplication. Omitted or empty lists impose no restriction; any non-list value,
including explicit `null`, or an invalid entry returns a configuration error
before constructing the DDGS client. Validation logs and the `error` value name
the field and generic reason without echoing the query or configured domain
values; the top-level `query` field remains present.

Entries use the same DNS/IDNA normalization as Serper: lowercase names, one
optional trailing dot, 1–63 character labels, at least two labels, and at most
253 characters after normalization. Scheme, path, port, wildcard, userinfo,
query operators, IP literals and single-label hosts are rejected. Matching
accepts the exact host or a dot-delimited subdomain, and exclusion wins over
inclusion. Duplicates are removed after normalization.

DDG applies these lists only as a stable post-filter over the current upstream
result set. It does not add `site:` operators, refill results, or issue a second
request. `max_results` remains the upstream request count; no additional local
`[:max_results]` slice is applied. Returned rows can therefore be fewer than
`max_results`, including zero, while an upstream that returns more matching rows
than requested keeps all of them. `total_results` is the actual filtered count.

An empty upstream result, or a result set the filters empty, returns a successful
empty envelope, never an `error` key. Search failures stay structured errors; under
the [shared failure rule](#search-and-fetch-failures-and-call-limits) the AI reads the
fixed unavailable sentence for them. Malformed/non-HTTP(S) URLs, userinfo, invalid hosts, and ports
that cannot be parsed or exceed 0–65535 are removed only when filtering is
enabled; omitted/empty-filter request and output behavior remains unchanged.
These settings do not affect `image_search` or the model-facing tool schema.
Source selection is not a factuality guarantee or a fetch allowlist.

#### You.com source filters

Replace the existing `web_search` entry in `config.yaml` with this one.

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.youcom.tools:web_search_tool
    max_results: 5
    include_domains: [example.com]
    exclude_domains: [ads.example.com]
```

Only operators can set these lists. Each accepts up to 10 domains before
deduplication and follows the [DuckDuckGo domain rules](#duckduckgo-source-filters).
Entries match the exact host and its subdomains. Exclusion takes precedence.
Omitting both lists or leaving them empty (`[]`) preserves existing behavior.
Invalid settings fail before any request: the AI is told search is unavailable,
and the log names the field and the reason, never the value.

With or without an API key, DeerFlow filters the original URLs locally,
preserving the order within each section (web first, then news). It applies
`max_results` to the remaining rows before the usual URL safety checks.
The request stays unchanged and DeerFlow makes no extra requests to replace
discarded results. With either filter enabled, the tool returns `[]` when
You.com finds no results or filtering removes every result. Without filters,
an empty response is handled as before.

#### Serper source filters

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.serper.tools:web_search_tool
    max_results: 5
    include_domains: [example.com, bücher.de]
    exclude_domains: [ads.example.com]
```

Each optional list accepts at most 10 entries (before deduplication). Omitted or
empty lists impose no restriction; explicit `null`, non-lists, or any invalid
entry fail the call before HTTP. The log line is `misconfigured
include_domains/exclude_domains`, without the query or configured domain values.
Entries must be domain names:
no surrounding whitespace, scheme, path, port, wildcard, IP literal or query
operator. Names are lowercased, one trailing dot is removed, and Python's IDNA
codec converts Unicode names to ASCII. DNS labels must be 1–63 characters and
the normalized domain at most 253 characters, with at least two labels.
Duplicates are removed after normalization.

Matching uses the exact hostname or a dot-delimited subdomain; `example.com`
does not match `notexample.com` or `example.com.evil.com`. Exclusion wins over
inclusion. With either list non-empty, malformed/non-HTTP(S) result URLs,
credentials in URLs, and invalid hosts or ports are discarded. No DNS lookup
or redirect resolution is performed. Unconfigured/empty-filter behavior stays
unchanged, including the legacy query trimming and 500-character truncation.

The adapter appends Google query operators, for example
`(news) (site:example.com OR site:example.org) -site:ads.example.com`, in the
existing Serper `q` field; it sends no provider-specific domain JSON fields.
After the existing query cleanup, the complete filtered query must fit 500
characters or the call fails before HTTP (the same `misconfigured` line).
Operators are never truncated or dropped. Model-supplied operators can affect
upstream retrieval, so the local hostname check always enforces the configured
scope. The returned `query` remains the cleaned original query, without appended
restrictions.

`time_range` still maps to `tbs`, and `max_results` caps the filtered results.
`total_results` reports the actual remaining count (zero with `results: []`
when none survive). No refill or relaxed-filter requests are made.
These settings do not affect `image_search` or the model-facing tool schema.
Source selection is neither a factuality guarantee nor a global URL-access
policy for fetch tools, browsers, or redirects.

Provider validation: [Google documents `site:` and subdomain behavior](https://developers.google.com/search/docs/monitor-debug/search-operators/all-search-site)
and [search exclusion syntax](https://support.google.com/websearch/answer/2466433).
[Serper describes its Google Search API](https://serper.dev/), but live Serper
operator handling has not been verified here. Upstream operators are best-effort;
offline mocked tests verify request composition and local filtering, not provider
retrieval behavior. No paid API calls are needed for the regression suite.

#### DeepSeek Web Search

DeepSeek's `web_search` provider calls the official Chat Completions endpoint
with the server-side `deepseek_web_search` tool. Set `DEEPSEEK_API_KEY` in the
Gateway environment and replace the active search provider in `config.yaml`:

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow.community.deepseek.tools:web_search_tool
    api_key: $DEEPSEEK_API_KEY
    model: deepseek-flash
    thinking: false
    max_results: 5
    timeout: 120           # Call limit in seconds, 1 to 120; the default is 20
    timeout_seconds: 120
    max_tokens: 8192
```

Set `thinking: true` to enable DeepSeek's multi-step thinking search. This
controls the model inside the search tool independently of the main DeerFlow
model. Boolean strings such as `"false"` are accepted for environment-variable
configuration. The default model is `deepseek-flash`; use a model that supports
DeepSeek's server-side web tools. See the official
[web tools documentation](https://api-docs.deepseek.com/zh-cn/guides/web_tools/).

The tool accepts `query` and `max_results` and returns JSON with `query`,
`total_results`, `results` (`title`, `url`, `snippet`), `answer`, and `truncated`.
Source URLs use the shared public-URL policy and are deduplicated. Sources cited
by the generated answer take priority, with search snippets preserved when
available. When retained sources have valid citation ranges, each result also
has a response-local `source_id`, and a top-level `citations` list pairs each
`excerpt` with its supporting `source_ids`. Resolve those IDs to the returned
source titles and URLs when citing a claim. For example:

```json
{"excerpt": "A claim supported by two pages.", "source_ids": [1, 2]}
```

Each distinct original range is represented once, in answer order, even when
several sources cite it. Identical text at different ranges remains separate.
Excerpts stay paired with their sources through tool-result sanitization and
optional PII redaction. If either boundary falls inside a redacted value, the
excerpt includes the whole placeholder. Responses without valid retained ranges
omit `citations` and `source_id`, keeping their usual fields. Long answers or
distinct long overlapping excerpts still use the normal tool-output budget and
externalization policy. `max_results` defaults to 5 and is capped at 50.
A configured value takes precedence over the tool argument. It limits returned
source links, while DeepSeek controls how many searches it executes and what
answer it generates.

`timeout_seconds` bounds the request, including server-side search and reasoning.
The call is also held to the search
[call limit](#search-and-fetch-failures-and-call-limits): 20 seconds unless the
entry's `timeout` raises it, to at most 120. `timeout_seconds` cannot extend the
call past that limit, so a thinking search that needs longer than 20 seconds needs
`timeout` as well.
`max_tokens` bounds generated output, including thinking. Both accept positive
numeric values or environment-variable strings. Boolean limits are rejected.
The API key can also be set directly through the tool's `api_key` field.
Configured keys take precedence over `DEEPSEEK_API_KEY`.

DeepSeek decides whether to search. A completed response with no usable public
sources returns `No results found`. Provider failures, malformed payloads,
timeouts and output-budget exhaustion return structured errors. These are
DeepSeek's own replies; it has not been converted to the
[shared failure rule](#search-and-fetch-failures-and-call-limits), so the AI reads
the fixed unavailable sentence for each of them, `No results found` included. A partial
response with usable sources sets `truncated: true` when it reaches its output
limit. Cancellation waits for HTTP transport cleanup to complete, including when
the caller is cancelled repeatedly during client teardown. Requests have no
automatic retries. DeepSeek bills model inference and server-side search/fetch
calls.

Offline regression tests use HTTPX mock transports. To explicitly run the paid
API checks for both thinking modes, export `DEEPSEEK_API_KEY` and run from
`backend/`:

```bash
DEER_FLOW_RUN_LIVE_TESTS=1 uv run pytest tests/test_deepseek_search_live.py -q
```

**Built-in Tools**:
- `web_search` - Search the web (DuckDuckGo, Tavily, Brave, Serper, Serply, Exa, InfoQuest, Tencent Cloud WSA, DeepSeek, Firecrawl, fastCRW, GroundRoute, Sofya, SpecStream, You.com)
- `web_fetch` - Fetch web pages (Jina AI, Crawl4AI, Exa, InfoQuest, Firecrawl, fastCRW, GroundRoute, Browserless, Sofya, SpecStream, Tavily, Unbrowse)
- `web_capture` - Capture rendered webpage screenshots as artifacts (Browserless)
- `image_search` - Search for reference images (DuckDuckGo, InfoQuest, Serper, Brave)
- `ls` - List directory contents
- `read_file` - Read file contents
- `write_file` - Write file contents
- `str_replace` - String replacement in files
- `bash` - Execute bash commands

#### Delegated Fetch Backend Isolation

Browserless, Crawl4AI, Firecrawl, and fastCRW perform navigation, redirects,
DNS resolution, and subresource loading in the backend's own network namespace.
Checking the submitted URL in the Gateway cannot constrain these later requests.
For `web_fetch`, and Browserless `web_capture`, DeerFlow therefore refuses to
delegate to a private, loopback, or otherwise unverifiable backend by default.
HTTP(S) backend endpoints resolving only to public addresses do not require an
isolation acknowledgement. For Firecrawl and fastCRW (as for Exa above), a refused
backend fails the call, logged as `misconfigured base_url/network_isolation_confirmed`;
Browserless and Crawl4AI keep their own refusal text.

The backend endpoint is the tool's `base_url`. Browserless defaults to
`http://localhost:3032`, Crawl4AI to `http://localhost:11235`, and Firecrawl to
its SDK's public cloud endpoint when `base_url` is unset. fastCRW uses
`base_url`, then `CRW_API_URL`, then `https://api.fastcrw.com/firecrawl`. The guard checks
the effective endpoint, including environment references in the config.

Before enabling a self-hosted backend, enforce an outbound policy on that
service that blocks private, loopback, link-local, shared (`100.64.0.0/10`),
other non-global, and cloud-metadata destinations, including redirects and
subresources. Then set `network_isolation_confirmed: true` on each tool using
that backend. Browserless fetch and capture are separate tool entries and each
needs the setting. Run `make doctor` to check for configurations that would be
refused. Existing localhost deployments need this migration before fetching or
capturing pages after an upgrade.

`network_isolation_confirmed` is an operator acknowledgement; it does not
install or verify an egress policy. `allow_private_addresses: true` controls
the submitted target URL only and never bypasses backend screening. Reserve it
for intentional internal targets and explicitly account for those destinations
in the backend's outbound policy. Neither setting relaxes the HTTP(S) requirement.
Backend DNS screening happens at validation time and does not pin the subsequent
client connection, so it cannot by itself close a DNS-rebinding window.

Browserless can be configured as an opt-in visual capture tool after its egress
policy is in place:

```yaml
tools:
  - name: web_capture
    group: web
    use: deerflow.community.browserless.tools:web_capture_tool
    base_url: http://localhost:3032
    # token: $BROWSERLESS_TOKEN
    network_isolation_confirmed: true  # Only after isolating Browserless egress
    output_format: png
    full_page: true
    viewport_width: 1280
    viewport_height: 720
    # allow_private_addresses: false  # SSRF guard; keep false in production
```

`web_capture` writes screenshots to the current thread's `/mnt/user-data/outputs`
directory and presents the image path through the standard artifact mechanism. By
default it refuses URLs that resolve to private, loopback, link-local,
shared (`100.64.0.0/10`, used by CGNAT and Tailscale), other non-global, or
cloud-metadata addresses; set `allow_private_addresses: true` only when you
intentionally point the tool at an internal target.

Each Browserless tool entry reads its request timeout from `timeout_s`, with
`timeout` as an alias when `timeout_s` is absent. The default is 30 seconds.
Zero, negative, and non-finite values fall back to the default with a warning.
Strings that cannot be parsed as numbers also trigger this fallback. HTTPX can
time out immediately for non-positive values. It raises an error for NaN and
applies no deadline for positive infinity. Browserless preserves positive finite
values in seconds, including very large values. These rules do not hold for a
`timeout` on the `web_fetch` entry: it is also the call limit, so a value outside
1–120 seconds, or one that is not a number, stops the configuration from loading.
`timeout_s` is not the call limit, and a `web_fetch` call ends at its limit (60
seconds unless `timeout` says otherwise) whatever `timeout_s` is. See
[call limits](#search-and-fetch-failures-and-call-limits).

Both `web_fetch` (Browserless provider) and `web_capture` need a running
Browserless instance. You can point `base_url` at [Browserless Cloud](https://www.browserless.io/)
(set `BROWSERLESS_TOKEN`) or run one locally with Docker:

```bash
# Browserless listens on port 3000 inside the container; map it to 3032 to
# match the default base_url (http://localhost:3032). Recent Browserless
# images always require a token — if you don't pass one, a random token is
# generated and requests without it are rejected — so set it explicitly.
docker run -d --name browserless -p 127.0.0.1:3032:3000 -e "TOKEN=local-dev-token" ghcr.io/browserless/chromium
```

Publishing a port does not isolate outbound traffic. Apply the egress policy
appropriate to your container platform before setting
`network_isolation_confirmed: true`; the command above only starts the service.

Then set the same token so the tool sends it (uncomment `token: $BROWSERLESS_TOKEN`
in the config above):

```bash
export BROWSERLESS_TOKEN=local-dev-token
```

Verify the instance is reachable before enabling the tool:

```bash
curl -sS "http://localhost:3032/screenshot?token=local-dev-token" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com", "options": {"type": "png"}}' \
  -o /tmp/browserless-check.png  # writes a PNG on success
```

For Docker Compose deployments, run Browserless as a service and point `base_url`
at the service name (e.g. `http://browserless:3000`) instead of `localhost`. See
the [Browserless project](https://github.com/browserless/browserless) for full
deployment and configuration options.

### Reading Referenced Conversations

Enable the read-only Gateway tool through the existing tools list:

```yaml
tools:
  - name: read_conversation
    group: conversation
    use: deerflow.tools.conversation:read_conversation
```

It is off by default. A run must explicitly submit `conversation_references`
and have `runs:read` permission before the lead agent receives this tool.
Custom agents must also permit the `conversation` tool group where they restrict
groups. References are limited to owned threads and the current run; they do not
enable history discovery, memory extraction or cross-user access. See the
[request contract and limits](API.md#referencing-a-previous-conversation).
Once the tool is listed, `GET /api/features` reports
`conversation_references.enabled: true` and the per-run cap, so a client can
show an entry point only where the tool exists; SDK clients that cannot add
top-level request fields pass the list as `context.conversation_references`.

Reader pages are sized to stay within the `tool_output` budget for
`read_conversation` (12,000 serialized characters by default), so they are not
externalized to `.tool-results`. To allow larger pages, raise
`tool_output.tool_overrides.read_conversation`; a page still holds at most
20,000 text characters.

### Sandbox

DeerFlow supports multiple sandbox execution modes. Configure your preferred mode in `config.yaml`:

**Local Execution** (runs sandbox code directly on the host machine):
```yaml
sandbox:
   use: deerflow.sandbox.local:LocalSandboxProvider # Local execution
   allow_host_bash: false # default; host bash is disabled unless explicitly re-enabled
```

**Docker Execution** (runs sandbox code in isolated Docker containers):
```yaml
sandbox:
   use: deerflow.community.aio_sandbox:AioSandboxProvider # Docker-based sandbox
   prewarm: true # optional: overlap likely sandbox work with the first model call
   prewarm_max_concurrent: 1 # pending or ready-but-unused prewarms per process/provider
```

For AIO images on the supported semver line (`1.9.3` through the recommended
`1.11.0` image), `sandbox.bash_command_timeout` is enforced server-side through
the `hard_timeout` API when the image exposes it. DeerFlow's legacy frozen
`all-in-one-sandbox:latest` image predates that API, so only the host-side
request is bounded there. On supported semver AIO images, `list_dir` uses a 60
second server-side hard timeout with a 65 second no-retry host envelope; the
frozen legacy image only gets the bounded host wait. Timed-out or otherwise
ambiguous commands are never replayed, and a partial `list_dir` result is never
returned as a complete listing.

Explicit AIO shell/bash session creation is a separate control-plane
operation. DeerFlow bounds those create requests to 5 seconds with SDK
retries disabled. If a response cannot prove whether creation committed,
DeerFlow does not replay the create or execute on that session id. The
affected creation plane is quarantined, bounded best-effort session cleanup
is attempted, and the container is recycled instead of being returned to the
warm pool. Session-level cleanup does not clear that quarantine because a
timed-out create may commit after cleanup has already returned.

`prewarm` is disabled by default and applies only to asynchronous AIO runs with
an unconditional outer execution-lease cleanup: the Gateway/embedded run worker
and native subagent executor. Direct `create_deerflow_agent(...).ainvoke()` and
`.astream()` calls retain ordinary lazy acquisition even when this setting is on.
For likely sandbox turns (for example, code fences or explicit shell commands),
startup can overlap the first model call. Authorization is checked before
speculation and checked again when a tool uses the sandbox. The acquisition
belongs to the run's execution lease; cancellation, model failure, and turns
without a sandbox tool drain startup and release that owner. Unused sandboxes
follow the provider's normal warm-pool/idle cleanup policy, so false positives
can still consume resources until eviction.

Internal prewarm handles and the non-serializable cleanup marker belong only in
server-owned runtime context, never checkpoint state. Register the marker only
inside an unconditional async execution-lease cleanup; revoke it during cleanup,
which must drain startup and release the owner even if no sandbox ID was published.

`prewarm_max_concurrent` is a positive integer, default `1`. It bounds pending
and ready-but-unused prewarms for each provider instance in a process. When
full, DeerFlow skips speculation without queuing or delaying foreground tools.
The limit is not a total-container cap or a deployment-wide quota; multiple
Gateway processes have separate budgets. Other providers and synchronous
embedded calls keep their existing acquisition behavior. Restart after changing
these settings. Use the [sandbox benchmarks](../scripts/benchmark/sandbox/README.md)
to measure first-tool wait, unused speculation, and resource pressure on your host.

**BoxLite micro-VM Sandbox** (runs sandbox code in daemonless OCI micro-VMs):
```yaml
sandbox:
   use: deerflow.community.boxlite:BoxliteProvider
   image: python:3.12-slim
   memory_mib: 1024                 # optional per-box memory cap
   cpus: 2                          # optional per-box vCPUs
   replicas: 3                      # max active + warm VMs per gateway process
   idle_timeout: 600                # warm VM idle seconds before stop; 0 disables idle reaping
   environment:
      PYTHONUNBUFFERED: "1"
```

Install the optional runtime before selecting this provider:

```bash
pip install "deerflow-harness[boxlite]"
```

BoxLite boxes are named from the effective `(user_id, thread_id)` scope and are
released into an in-process warm pool after each turn. The same user/thread can
reclaim its warm VM on the next acquire; different threads cannot share a VM.
`replicas` caps active plus warm VMs. When the cap is reached only warm VMs are
evicted; active VMs continue and the provider may temporarily exceed the cap if
all boxes are active.

**Docker Execution with Kubernetes** (runs sandbox code in Kubernetes pods via provisioner service):

This mode runs each sandbox in an isolated Kubernetes Pod on your **host machine's cluster**. Requires Docker Desktop K8s, OrbStack, or similar local K8s setup.

```yaml
sandbox:
   use: deerflow.community.aio_sandbox:AioSandboxProvider
   provisioner_url: http://provisioner:8002
   provisioner_api_key: $PROVISIONER_API_KEY
```

When using Docker development (`make docker-start`), DeerFlow starts the `provisioner` service only if this provisioner mode is configured. In local or plain Docker sandbox modes, `provisioner` is skipped.

The provisioner answers `401` to every `/api/*` request without a matching
`X-API-Key`, and to every request while its `PROVISIONER_API_KEY` is empty. Set
`PROVISIONER_API_KEY` in the root `.env` (`openssl rand -hex 32`).
`make docker-start` passes it to the provisioner and the Gateway, and
`provisioner_api_key` sends it with every provisioner request.

Remote/provisioner backends default to explicit file synchronization because
DeerFlow cannot infer whether their `/mnt/user-data` mount points reference the
same storage as the Gateway. When the deployment guarantees that both sides use
the same thread user-data directories, opt out of that extra transfer:

```yaml
sandbox:
  use: deerflow.community.aio_sandbox:AioSandboxProvider
  provisioner_url: http://provisioner:8002
  provisioner_api_key: $PROVISIONER_API_KEY
  thread_data_mounts: true
```

Leave `thread_data_mounts` unset to retain backend auto-detection. Set it to
`false` to force explicit synchronization even for a local container backend.
Only set it to `true` after verifying the Gateway's
`users/{user_id}/threads/{thread_id}/user-data` directory and the sandbox's
`/mnt/user-data` are the same storage; a false positive skips synchronization
and makes newly uploaded files unavailable inside the sandbox.

See [Provisioner Setup Guide](../../docker/provisioner/README.md) for detailed configuration, prerequisites, and troubleshooting.

**E2B Cloud Sandbox** (runs sandbox code in [E2B](https://e2b.dev) cloud micro-VMs):

```yaml
sandbox:
   use: deerflow.community.e2b_sandbox:E2BSandboxProvider
   api_key: $E2B_API_KEY            # required; or set the E2B_API_KEY env var
   template: code-interpreter-v1     # e2b sandbox template id
   # domain: e2b.dev                # optional; for self-hosted e2b deployments
   home_dir: /home/user             # /mnt/user-data is remapped under this directory
   idle_timeout: 600                # forwarded to e2b's server-side set_timeout()
   replicas: 3                      # max concurrent sandboxes per gateway process
   mount_upload_deadline_seconds: 120  # per-sandbox time budget for mount uploads (seconds)
   ownership:                       # use Redis when more than one gateway shares E2B
     type: redis
     redis_url: $REDIS_URL
   reconciliation_interval_seconds: 60
   reconciliation_grace_seconds: 120
   reconciliation_orphan_ttl_seconds: 3600
   reconciliation_max_pages: 10
   reconciliation_max_items: 200
   reconciliation_max_seconds: 15
   mounts:                          # one-shot upload of host files at sandbox start
     - host_path: /path/on/host
       container_path: /home/user/shared
       read_only: false
   environment:                     # forwarded to the sandbox at create time
     OPENAI_API_KEY: $OPENAI_API_KEY
```

`e2b-code-interpreter` is bundled as a core dependency of `deerflow-harness`,
so no extra install step is needed; just supply your API key and switch the
provider in `config.yaml`.

Notes specific to `E2BSandboxProvider`:

- Each DeerFlow thread is bound to its E2B sandbox via metadata
  (`deer_flow_user`, `deer_flow_thread`, `deer_flow_skills_root`). Startup and
  periodic reconciliation probe every bounded candidate, adopt one healthy
  canonical sandbox, and reap duplicates after a grace period. A sandbox whose
  skills root differs from the provider's startup snapshot is never adopted and
  is reaped after the same grace period once no live peer owns it.
  Provider-tagged entries without a complete user/thread identity are reaped
  only after the orphan TTL.
- Ownership leases prevent one gateway from adopting or destroying a sandbox
  another live gateway is responsible for. The default in-memory store is safe
  only for one gateway process. Multi-worker/load-balanced deployments must use
  `sandbox.ownership.type: redis`; an existing Redis stream bridge configuration
  is inferred automatically.
- Reconciliation is bounded by page, item, and wall-clock limits. Its summary log
  exposes discovered, adopted, duplicate, deferred, killed, dead, and budget-exhausted
  counts for operational monitoring.
- Idle expiry is enforced server-side by e2b's `set_timeout()`. The provider
  refreshes the timeout on every release so warm sandboxes stay alive long
  enough for the next acquire.
- `mounts` are uploaded once when the sandbox starts; e2b cannot host bind-mount
  the gateway filesystem, so changes inside the sandbox are not reflected back
  on disk automatically. Use the `download_file` tool or write outputs under
  `/mnt/user-data/outputs/` (which is mapped to `home_dir/outputs/` inside the
  sandbox and surfaced through the standard artifact pipeline) to ship files
  back to the gateway.
- `mount_upload_deadline_seconds` sets the per-sandbox time budget for mount
  uploads. The provider checks it before each mount, during directory preflight,
  and before each SDK write. The deadline does not interrupt active filesystem or
  E2B SDK calls. Omitting the key preserves the 120-second default. Values below
  1 are clamped to 1; non-numeric or null values fall back to the default.

**OpenSandbox Remote Sandbox** (runs code through an OpenSandbox deployment):

```yaml
sandbox:
   use: deerflow.community.opensandbox:OpenSandboxProvider
   image: python:3.11
   api_key: $OPEN_SANDBOX_API_KEY     # optional when the SDK env var is set
   domain: localhost:8080             # OPEN_SANDBOX_DOMAIN fallback
   protocol: http
   request_timeout: 30                # management request timeout seconds
   ready_timeout: 30                  # create/readiness timeout seconds
   use_server_proxy: false            # proxy execd/file traffic through server
   secure_access: false               # per-sandbox endpoint token; Kubernetes + gateway mode only
   resource: {cpu: "2", memory: 4Gi}  # sandbox limits; omitted = SDK default 1 CPU / 2Gi
   resource_requests: {cpu: "1", memory: 2Gi}  # sandbox requests; omitted = server default
   sandbox_timeout: 14400             # remote lifetime; 0 = explicit cleanup
   bash_command_timeout: 600          # default remote command timeout seconds
   replicas: 3                        # active + warm cap per gateway process
   overflow_policy: wait              # optional: reject adds a process-local hard cap
   idle_timeout: 600                  # warm seconds before destroy; 0 disables
   environment:
      PYTHONUNBUFFERED: "1"
```

`use_server_proxy` and `secure_access` accept YAML booleans. Omitted or `null`
values default to `false`. Quoted values such as `"false"` cause a provider
startup error.

`resource` and `resource_requests` map resource names to Kubernetes quantities
(`cpu`, `memory`, or any name the OpenSandbox runtime accepts). They become the
sandbox's limits and requests. Without `resource`, the SDK asks for 1 CPU and
2Gi; without `resource_requests`, the server decides the requests.

Only Kubernetes runtimes apply `resource_requests`; the Docker runtime ignores
them. On Kubernetes, a request you omit defaults to its limit, and every request
must fit within its limit. That includes the SDK default limits: setting only
`resource_requests: {cpu: "2", memory: 4Gi}` sends limits of 1 CPU and 2Gi, and
the sandbox creation fails. Set `resource` whenever requests exceed those
defaults. Blank names or quantities and zero, negative or non-finite numbers
cause a provider startup error.

Install the optional SDK before selecting this provider:

```bash
pip install "deerflow-harness[opensandbox]"
```

For a source checkout, add `opensandbox` to `UV_EXTRAS` in the root `.env`.
For an image deployment, build your own backend with
`--build-arg UV_EXTRAS=postgres,opensandbox` to include the locked SDK
alongside PostgreSQL support. A nonempty `UV_EXTRAS` overrides the extras
detected from `config.yaml`, so list each extra your deployment needs.

The provider creates a sandbox per effective user/thread scope and parks it in
an in-process warm pool after each turn. The same scope can reclaim it after a
health check; another user or thread cannot. Create-time readiness and
`/mnt/user-data/{workspace,uploads,outputs}` bootstrap failures are cleaned up
before `acquire()` returns. Each remote owns an independent SDK transport.
Operations renew the configured server-side lifetime, and commands without an
explicit timeout use `bash_command_timeout`; a longer explicit timeout extends
the renewal horizon to cover the command. Operations on one remote are
serialized so a shorter renewal cannot overwrite an in-flight command's
horizon. File transfer uses OpenSandbox's native filesystem API; bounded
`find`/`grep` commands implement the directory and content-search surface.
Downloads are restricted to `/mnt/user-data` and all file paths reject
traversal. Multi-process discovery and ownership coordination are not yet
implemented, so `replicas` is a per-Gateway-process soft cap by default. With
`overflow_policy: reject`, it becomes a process-local hard cap that also counts
in-flight creates. If all slots are occupied and no warm sandbox can be evicted,
acquisition raises `SandboxCapacityExceededError` before calling the SDK. This
can protect a namespace ResourceQuota only when one Gateway process owns the
provider and `replicas` does not exceed the quota's pod capacity.

Choose between local execution or Docker-based isolation:

**Option 1: Local Sandbox** (default, simpler setup):
```yaml
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
  allow_host_bash: false
```

`allow_host_bash` is intentionally `false` by default. DeerFlow's local sandbox is a host-side convenience mode, not a secure shell isolation boundary. If you need `bash`, prefer `AioSandboxProvider`. Only set `allow_host_bash: true` for fully trusted single-user local workflows.

When `LocalSandboxProvider` runs under `make up`, it runs inside the `deer-flow-gateway` container. In that mode, `sandbox.mounts[].host_path` is resolved from the gateway container's filesystem, not from your Docker host. If you need a local-sandbox custom mount in production Docker, bind the host directory into the gateway service first, then use the in-container path in `config.yaml`:

```yaml
# docker/docker-compose.yaml or an override file
services:
  gateway:
    volumes:
      - ${DEER_FLOW_REPO_ROOT}/.deer-flow/knowledge:/app/.deer-flow/knowledge:ro
```

```yaml
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
  mounts:
    - host_path: /app/.deer-flow/knowledge
      container_path: /mnt/knowledge
      read_only: true
```

If the configured `host_path` is not visible to the gateway process, DeerFlow logs an error and ignores that mount.

**Option 2: Docker Sandbox** (isolated, more secure):
```yaml
sandbox:
  use: deerflow.community.aio_sandbox:AioSandboxProvider
  port: 8080
  container_prefix: deer-flow-sandbox

  # Optional: Additional mounts
  mounts:
    - host_path: /path/on/host
      container_path: /path/in/container
      read_only: false
```

When you configure `sandbox.mounts`, DeerFlow exposes those `container_path` values in the agent prompt so the agent can discover and operate on mounted directories directly instead of assuming everything must live under `/mnt/user-data`. See [Skills and sandbox paths](#skills-and-sandbox-paths) for Windows, WSL, and Docker path examples.

Trailing slashes in `container_path` values are normalized when the config is loaded (`/mnt/reports/` behaves like `/mnt/reports`) — this applies to both `sandbox.mounts[].container_path` and `skills.container_path` — and the container root `/` or an empty value is rejected; mount a specific directory instead.

#### Sandbox network policy

Local Docker AIO sandboxes can opt into an outbound policy:

```yaml
sandbox:
  use: deerflow.community.aio_sandbox:AioSandboxProvider
  network:
    mode: allowlist
    allow_domains:
      - pypi.org
      - files.pythonhosted.org
      - registry.npmjs.org
    approval: prompt
    temporary_grant_ttl: 300
```

`open` (the compatibility default) keeps normal Docker egress. `isolated`
places each sandbox on a per-sandbox internal bridge and denies all outbound
traffic. `allowlist` uses the same bridge and a trusted sidecar that supports
HTTP and HTTPS CONNECT only. Exact domains and leading wildcards such as
`*.pythonhosted.org` are accepted; URLs, ports, and a catch-all `*` are
rejected. Traffic that ignores proxy environment variables still has no route
out of the internal bridge. DeerFlow also sets the upstream AIO image's
`PROXY_SERVER`/`PROXY_EXCLUDE` variables so its Chromium service uses the same
policy sidecar; standard upper/lower-case HTTP, HTTPS, and ALL proxy variables
cover shell and package-manager clients.

The sidecar is dual-homed between the sandbox's internal bridge and a separate
per-sandbox egress bridge with inter-container communication disabled. It is
never attached to Docker's shared default `bridge`, so unrelated containers
cannot reach its container address directly. Its published sandbox-API relay
also requires a cryptographically random per-sandbox token, so containers on
other bridge networks cannot use Docker's host-port mapping to bypass that
separation. Only the sidecar is attached to the egress bridge; outbound traffic
still goes through Docker NAT.

Plain HTTP connections carry exactly one fully framed, policy-checked request;
the sidecar closes the upstream connection afterward so a pipelined request
cannot reuse the first request's decision. HTTP field names are parsed once,
must use the RFC token grammar with the colon immediately following the name,
and malformed or ambiguous fields are rejected before any policy lookup or
forwarding. HTTPS CONNECT validates both the
CONNECT authority and the TLS ClientHello SNI without intercepting TLS. Because
the encrypted HTTP `Host`/`:authority` remains invisible, a deliberately
malicious client may still reach another virtual host co-located on an allowed
endpoint if that server accepts a mismatched inner authority. Deployments that
require strict origin-level HTTPS isolation should use `isolated` mode or an
operator-managed TLS-inspecting egress gateway.

With `approval: prompt`, a denied public domain becomes a Human Input card with
**Deny**, **Allow temporarily**, and **Allow for this sandbox** choices. DeerFlow
does not replay the failed command after approval because it may already have
performed local side effects; the agent must retry it explicitly. Non-interactive
runs auto-deny without opening a card or waiting for input.

Only one question is open at a time. When a tool asks the person something and
the sidecar refused a connection during the same call, the network card waits
for a later sandbox call.

If the sidecar does not answer within 10 seconds, or `docker exec` cannot run,
nothing is assumed about the decision. The tool result is kept and no card
opens. An answer to a card stops the turn with a message that the decision
could not be confirmed, because the sidecar may or may not have applied it. The
log names the kind of command and the error, never the request ID.

The sidecar records denials in a fixed-size tmpfs, so it keeps that history
bounded: a sandbox can request an unlimited number of unique hosts, and a full
tmpfs would stop both denial recording and approval handling. Once the limit is
reached it drops denials that were superseded by another approval card, then
trims resolved history — ordered by when each decision was applied, so a card
answered just now is kept — to leave room for pending approvals. A card that is
currently awaiting a decision is never dropped, so a burst of unanswered cards
can exceed the limit, but reaching that needs one poll per tool call rather
than a flood. Persisted request fields are truncated (the method to 16
characters), so the row limit also bounds the bytes on disk. Recording is best
effort: if the policy database cannot be read or written, the request is still
denied with the policy message instead of the connection being closed. A failed
policy lookup denies without recording, so a transient database error cannot
create an approval card for a destination that already holds a grant.

The sidecar rejects hostnames that policy does not allow before DNS resolution;
allowed hostnames that resolve to loopback, private, link-local, multicast,
IPv6 ULA/site-local, or cloud metadata destinations are rejected and can never
be approved. This screening also unwraps IPv6 spellings that carry an IPv4
destination — IPv4-mapped, 6to4, NAT64 (`64:ff9b::/96`), IPv4-translated
(`::ffff:0:0:0/96`), and the deprecated IPv4-compatible form — and judges the
embedded IPv4 address, while NAT64 spellings of public IPv4 targets stay
reachable. The RFC 8215 local-use translation prefix (`64:ff9b:1::/48`) is
rejected explicitly. Operator-defined NAT64 prefixes outside `64:ff9b::/96`
are not recognized.
Raw TCP/UDP, Git-over-SSH, and other non-HTTP protocols remain unavailable in
restricted modes.

Restricted modes currently require the local Docker backend and Docker Engine
28 or newer. They fail closed on Apple Container, provisioner mode, and older
engines. DeerFlow applies Engine 28's isolated bridge gateway mode to both IPv4
and IPv6 so the sandbox cannot reach services bound to either host-side bridge
address. The sandbox, sidecar, internal network, and egress network carry a
digest of the effective policy, proxy source, and image reference; startup and
reconciliation destroy and recreate a persisted resource set when that identity
or its required network properties no longer match. Docker sandboxes in every
mode also carry stable identity and mode labels. After a Gateway restart,
changing between `open` and a restricted mode is therefore reported as an
incompatible persisted sandbox and replaced only after the normal ownership,
orphan-grace, and teardown fences. Unlabelled open containers from older
DeerFlow versions are recognized when they use the configured image and retain
their published API port. Docker Desktop is detected
from the daemon, not the Gateway process, so Docker-outside-of-Docker deployments
handle its synthetic DNS range correctly. The policy sidecar publishes only its
fixed sandbox-API relay back to the Gateway; the sandbox API itself is not
published. DeerFlow generates a separate relay token for each sandbox, requires
it on every new relay connection, reconstructs it from Docker during discovery,
and injects it only into Gateway control-plane clients. The token is excluded
from `SandboxInfo` serialization, representations, and command logs.
Mirror or digest-pin `network.proxy_image` in production environments that
require supply-chain pinning.

#### Sandbox container network exposure and hardening

The sandbox HTTP API (`/v1/shell/*` and friends) has no authentication: anyone who can reach a published sandbox port can execute arbitrary commands in that sandbox. For bare-metal Docker sandbox runs that use localhost, DeerFlow binds the sandbox port to `127.0.0.1` so it is not exposed on other host interfaces. For Docker-outside-of-Docker deployments that connect through `host.docker.internal`, the port is bound to the address that hostname actually resolves to — the daemon's `host-gateway-ip` mapping (customizable, possibly IPv6) — so the published port and the address the gateway connects to always match, and the port is no longer published on external network interfaces (previously it was bound to `0.0.0.0`). On Docker Desktop, resolving `host.docker.internal` yields an internal VM gateway address that the host OS cannot bind; because Docker Desktop forwards `host.docker.internal` to host loopback, DeerFlow defaults to `127.0.0.1` for `host.docker.internal` on Desktop daemons. Custom non-loopback sandbox hosts continue to bind their resolved address. If resolution fails, the Docker default bridge gateway (via `docker network inspect bridge`, falling back to `172.17.0.1`) is used as a best-effort bind and a warning is logged. Set `DEER_FLOW_SANDBOX_BIND_HOST` explicitly if your deployment needs a different bind address; setting it to `0.0.0.0` restores the legacy broad bind, which re-exposes the unauthenticated exec API on every interface and should be paired with an external firewall.

Local Docker sandbox containers are also hardened by default: all Linux capabilities are dropped (`--cap-drop=ALL`) except a five-capability compatibility allowlist — `CHOWN`, `FOWNER`, `SETUID`, `SETGID`, and `DAC_OVERRIDE` — while privilege escalation across exec stays blocked with `no-new-privileges` and CPU/memory/PID resources are bounded. `CHOWN`/`SETUID`/`SETGID` support the runtime user handoff and `DAC_OVERRIDE` supports the root nginx master's writes to gem-owned logs. `FOWNER` is specifically required by the newer AIO 1.11.x startup path (regression-tested against the recommended 1.11.0 image), which runs `chmod /run/user/1000` after capabilities are dropped. Images that do not perform that `chmod` do not need `FOWNER`; DeerFlow deliberately does not guess a smaller set from mutable tags, digests, or arbitrary custom images, so the default compatibility allowlist remains version-agnostic.

A custom image that is already fully initialized as a non-root user and needs none of those compatibility capabilities should set `DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS=0` to drop the whole set. This is an all-or-nothing opt-out, not a per-capability selector: an older or custom root-initialized image that does not need `FOWNER` may still require `CHOWN`, `SETUID`, `SETGID`, or `DAC_OVERRIDE` and should therefore leave the compatibility set enabled. Retained capabilities remain available for the container's lifetime and can let sandboxed code change ownership or mode on accessible bind-mounted paths, impersonate mounted-file UIDs/GIDs, or bypass discretionary access checks. `no-new-privileges` does **not** mitigate that existing-capability risk — it only blocks gaining new privileges across exec. One hardening knob is relaxed by default: the shipped AIO image runs with `seccomp=unconfined` because its Chromium browser does not start under Docker's default seccomp profile (syscall filtering is disabled — see the two seccomp variables below to change that). The following environment variables (set them in the gateway process, e.g. via `.env` loaded by docker-compose, or the gateway service `environment:`) tune or disable each knob:

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `DEER_FLOW_SANDBOX_BIND_HOST` | loopback (localhost or Docker Desktop with `host.docker.internal`) / host-gateway-ip / bridge gateway | Host interface for the sandbox `-p` publish. Must be an IP literal (bare or bracketed IPv6) or a hostname, which is resolved to an address first — Docker publish specs do not accept hostnames. `0.0.0.0` restores the legacy broad bind (risky). |
| `DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED` | on | The shipped AIO image's Chromium browser does not start under Docker's default seccomp profile (see the upstream agent-infra sandbox FAQ), so `seccomp=unconfined` remains the default. Set to `0` to run with the built-in profile — passed explicitly as `seccomp=builtin`, so a daemon configured with a different default cannot weaken the opt-out — and only for images verified to start and pass browser checks with it. |
| `DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS` | on | Keeps the five-capability compatibility set (`CHOWN`/`FOWNER`/`SETUID`/`SETGID`/`DAC_OVERRIDE`). `FOWNER` specifically covers the newer AIO 1.11.x startup `chmod /run/user/1000` path (tested with 1.11.0); images without that step do not need `FOWNER`, but DeerFlow does not infer per-image capability subsets from tags/digests/custom images. Set to `0` only for images that need none of the five — the switch drops the entire set. |
| `DEER_FLOW_SANDBOX_SECCOMP_PROFILE` | unset | Path to a custom seccomp profile (e.g. a restricted, Chromium-compatible one built from Docker's default plus the namespace syscalls Chromium needs). Takes precedence over the unconfined default. |
| `DEER_FLOW_SANDBOX_MEMORY` | `2g` | `--memory` limit per sandbox container. `0`/`none` disables the limit. |
| `DEER_FLOW_SANDBOX_CPUS` | `2` | `--cpus` limit per sandbox container. `0`/`none` disables the limit. |
| `DEER_FLOW_SANDBOX_PIDS_LIMIT` | `512` | `--pids-limit` per sandbox container (fork-bomb guard). `0`/`none` disables the limit. |
| `DEER_FLOW_SANDBOX_CONTAINER_USER` | unset (image default) | Passed through as `--user` (e.g. `1000:1000`). The default AIO image's user is upstream-controlled, so DeerFlow does not force one; set this only if you know your image's runtime user. |
| `DEER_FLOW_SANDBOX_NETWORK` | unset (daemon default network) | Legacy `open`-mode escape hatch passed through as `--network`. Prefer `sandbox.network` for managed isolation. `host`, `container:<name>`, and `none` are rejected at startup. Restricted modes ignore this variable and use their own per-sandbox internal network. |

These hardening flags are Docker-only; Apple Container (`container` runtime) keeps its previous, unhardened invocation and therefore supports only `network.mode: open`. On macOS, an `open` Gateway normally prefers Apple Container, but it keeps using Docker while the configured sandbox prefix has managed Docker sandboxes so startup reconciliation can safely replace resources left by a restricted-mode deployment before the runtime changes.

Kubernetes sandbox Pods created by the provisioner are hardened separately: they set `automountServiceAccountToken: false` and `enableServiceLinks: false`, so sandboxed code receives neither a ServiceAccount token nor same-namespace Service environment variables. DNS resolution is unchanged, and the API server's `KUBERNETES_*` link variables (including `KUBERNETES_SERVICE_HOST` and `KUBERNETES_SERVICE_PORT`) are still injected. A sandbox that needs a cluster endpoint must receive it explicitly through `sandbox.environment`. This hardening applies only to Pods created after the change: existing sandbox Pods keep their original spec until they are recreated, and a provisioner that predates the change does not apply it.

Sandbox control-plane HTTP calls to loopback/private IPs, single-label cluster
hosts, and Docker/Podman internal hostnames bypass `HTTP_PROXY`/`HTTPS_PROXY`
inside the client. This prevents an inherited proxy from returning a misleading
502 for a healthy local sandbox. Externally hosted sandbox FQDNs and public IPs
continue to use the normal environment proxy configuration.

### AIO shell-session capacity

Each concurrently running native subagent uses one persistent AIO shell session.
The semver AIO images from `1.9.3` through `1.11.0` default
`MAX_SHELL_SESSIONS` to 10 and evict the oldest idle session when an eleventh is
created. Each run needs `2 * subagent_runtime.max_running + 3` sessions for
the lead and helper shells, snapshot controls and an abort control. Ordinary
containers and provisioner Pods keep the image default when it suffices.

For a synth sandbox, set `sandbox.max_runs_per_synth_sandbox` to a positive
integer (default 2) and restart the Gateway. The persistent shell pool is
the largest of ten, the per-run requirement times this limit, and the explicit
session setting. Counts above 2,147,483,647, including the product, fail startup.
The Gateway checks the actual pool before reuse and replaces an undersized
sandbox after active work drains. Lowering the limit restricts admission
even if the current pool is larger. This leaves replicas, CPU and memory unchanged.

The separate `bash.exec` API uses its own `AIO_BASH_MAX_SESSIONS` pool rather
than `MAX_SHELL_SESSIONS`. DeerFlow nevertheless creates and closes an explicit
transient bash session around every env-bearing command, so request-scoped
secrets and completed command sessions are not retained.

You may set `sandbox.environment.MAX_SHELL_SESSIONS` explicitly. It must be a
positive integer at least as large as `2 * subagent_runtime.max_running + 3`, or the
provider fails at startup with the conflicting values. The setting is applied
when a sandbox is created. Persisted local containers and provisioner Pods report
their effective value; DeerFlow replaces one whose capacity is below the current
requirement instead of reusing it. Reuse checks also apply when no explicit
override is needed for new containers: a previously configured lower limit must
still fit the current concurrency. The Gateway waits for existing ownership and
the orphan recovery grace before replacing an incompatible sandbox. A create
request that encounters a lower-capacity Pod returns HTTP 409 without deleting
it; a later acquisition can discover and replace it through that same ownership
check.

If a Service survives deletion of its old Pod, a later create repairs the
missing Pod. A failed capacity read other than a Pod-not-found response remains
an error and does not authorize replacement.

### Building a Custom AIO Sandbox Image

`AioSandboxProvider` talks to the sandbox container through the `agent-sandbox` SDK. The Dockerfile for the default `enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:latest` image is not part of this repository; DeerFlow treats that image as an upstream AIO sandbox runtime.

For persistent system or language dependencies, extend the published image and keep its startup command intact:

```dockerfile
FROM enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:latest

USER root
# Example user dependency; not required by DeerFlow itself.
RUN apt-get update \
    && apt-get install -y --no-install-recommends graphviz \
    && rm -rf /var/lib/apt/lists/*

# Example Python dependency for work done inside the sandbox.
RUN python -m pip install --no-cache-dir pandas

# Do not override ENTRYPOINT or CMD; keep the upstream sandbox server startup.
```

Use the custom image in local Docker or Apple Container mode with `sandbox.image`:

```yaml
sandbox:
  use: deerflow.community.aio_sandbox:AioSandboxProvider
  image: your-registry/your-aio-sandbox:tag
```

In provisioner mode, sandbox Pods are created by the provisioner service, so configure the provisioner `SANDBOX_IMAGE` environment variable instead of `sandbox.image`. See the [Provisioner Setup Guide](../../docker/provisioner/README.md#custom-sandbox-image).

If you rebuild the runtime from scratch instead of extending the published image, it must expose the same HTTP API used by `agent-sandbox`. DeerFlow currently depends on:

- `sandbox.get_context()`, including `home_dir`
- `shell.exec_command(...)`
- `bash.exec(...)` — only exercised for per-command environment injection (skills that declare `required-secrets`). The `/v1/bash/*` routes exist since upstream all-in-one-sandbox `1.9.3`; on older images (including a `latest` tag still frozen on the `1.0.0.x` line) DeerFlow fails fast with an actionable error instead of surfacing the raw 404. Pin `sandbox.image` to `1.9.3` or newer (e.g. `1.11.0`) and recreate the sandbox container to use `required-secrets` with the AIO sandbox.
- `file.read_file(...)`
- `file.write_file(...)`, including base64 writes for binary content
- streamed `file.download_file(...)`
- `file.glob_files(...)`
- `file.grep_files(...)`
- `file.list_path(...)`

Custom images must also keep these compatibility constraints:

- The container should listen on the configured sandbox port, `8080` by default.
- `/mnt/user-data` must remain writable because DeerFlow mounts thread workspace, uploads, and outputs there.
- `home_dir` comes from the sandbox context endpoint; do not assume DeerFlow hardcodes it.
- Shell command handling must remain compatible with serialized `exec_command` calls. DeerFlow serializes shell access on the host side to avoid corrupting the sandbox's persistent shell session.

### Skills

Configure the skills directory for specialized workflows:

```yaml
skills:
  # Gateway-visible source root (optional; see resolution order below)
  path: /custom/path/to/skills

  # Agent-facing POSIX path (default: /mnt/skills, including on Windows)
  container_path: /mnt/skills
```

#### Skills and sandbox paths

Choose paths from the filesystem of the process that reads them:

| Setting | Meaning |
| --- | --- |
| `skills.path` | Source directory read by the Gateway, containing `public/` and any legacy `custom/` skills. It is not the path the agent uses. |
| `skills.container_path` | Agent-facing skills root, normally `/mnt/skills`. DeerFlow prepares the enabled skill views beneath this root; do not add a second `sandbox.mounts` entry for skills. |
| `sandbox.mounts[].host_path` | Existing absolute source directory. With `LocalSandboxProvider`, it must be visible to the Gateway process. With local AIO Docker, it must be available to the Docker daemon creating the sandbox. |
| `sandbox.mounts[].container_path` | Absolute POSIX path used by agent tools, such as `/mnt/shared`, on every host OS. Local mode maps it to the source; AIO Docker bind-mounts the source there. |

Skills source resolution is: explicit `skills.path`, then `DEER_FLOW_SKILLS_PATH`,
then `<project-root>/skills`. The project root is `DEER_FLOW_PROJECT_ROOT` when
set, otherwise the Gateway process's working directory. Relative skill source
paths use that root, **not the directory containing `config.yaml`**. If the default
directory is absent, a source checkout also tries its repository `skills/`
directory. Use an absolute path to remove ambiguity; `~` is not expanded in
these path fields. Changing `skills.path` does not relocate per-user custom
skills, which live under `DEER_FLOW_HOME/users/<user-id>/skills/custom/`.

For a Gateway running directly on the machine with `LocalSandboxProvider`,
adapt the two source paths in this example to your platform:

```yaml
skills:
  path: /home/alice/deer-flow/skills
  container_path: /mnt/skills
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
  mounts:
    - host_path: /home/alice/data
      container_path: /mnt/shared
      read_only: true
```

| Gateway environment | Example `skills.path` | Example `sandbox.mounts[].host_path` |
| --- | --- | --- |
| Linux | `/home/alice/deer-flow/skills` | `/home/alice/data` |
| macOS | `/Users/alice/deer-flow/skills` | `/Users/alice/data` |
| Native Windows Python (including when launched from Git Bash) | `'D:/deer-flow/skills'` | `'D:/data'` |
| Linux Python inside WSL, using files on Windows drive D | `/mnt/d/deer-flow/skills` | `/mnt/d/data` |

Keep both `container_path` values unchanged. For example, an agent reads
`/mnt/shared/report.csv`; native Windows resolves that to `D:/data/report.csv`,
while WSL resolves it to `/mnt/d/data/report.csv`. WSL-native files can instead
use `/home/alice/...`. Native Windows paths can use forward slashes as above,
or single-quoted backslashes (`'D:\data'`). Plain, unquoted YAML scalars also keep
backslashes literal; only double-quoted scalars interpret backslash escapes.
These are path examples; the [local development prerequisites](../../docs/guide/deployment.md#option-2-local-development)
still apply, including the documented WSL limitations of the startup scripts.

**Gateway in Docker:** both bundled Compose files mount the repository's
`skills/` at `/app/skills` and set `DEER_FLOW_PROJECT_ROOT=/app`. Leave
`skills.path` unset, or use `/app/skills`. To use another host skills directory,
replace that Gateway volume's source and keep its container destination consistent
with `skills.path`; a host path such as `D:/deer-flow/skills` is not a path inside
the Linux Gateway container.

For local-sandbox custom directories, use the two-step [Gateway bind mount
example](#sandbox) above: Docker host directory → Gateway-visible `host_path` →
agent-facing `container_path`. In AIO Docker-outside-of-Docker mode, custom mounts
go directly from the Docker host to the sandbox: on a Linux Docker host,
`host_path: /srv/data` and `container_path: /mnt/shared` expose `/srv/data` there,
even if the Gateway sees the same directory at `/app/data`. Do not substitute
`/app/data` unless it is also the intended source on the Docker host. These local
mount examples do not configure Kubernetes PVCs or remote sandbox storage.

For the AIO provider (including the Kubernetes provisioner) and E2B,
`skills.container_path` is captured when the provider starts and must be one
canonical absolute, non-root POSIX path. Do not use redundant separators,
`.`/`..`, or a path that contains or sits below DeerFlow's reserved mounts
(`/mnt/user-data`, `/mnt/acp-workspace`, or `/mnt/integrations/lark-cli`).
Restart the Gateway after changing it so sandbox identities and mounts use the
same root. E2B also records the root in remote metadata and refuses to adopt a
VM created for another root.

**How Skills Work**:
- Public and legacy skills use the configured source root; user-installed custom skills use the per-user runtime directory above
- Each skill has a `SKILL.md` file with metadata
- Skills are automatically discovered and loaded
- Available in both local and Docker sandbox via path mapping

Skill installs and agent-managed skill writes also run through native deterministic SkillScan before the LLM scanner:

```yaml
skill_scan:
  enabled: true
```

Set `skill_scan.enabled: false` to disable only the deterministic analyzers. Safe archive extraction and the LLM-based skill scanner still run.

**Per-Agent Skill Filtering**:
Custom agents can restrict which skills they discover and activate by defining a `skills` field in their `config.yaml` (located at `workspace/agents/<agent_name>/config.yaml`):
- **Omitted or `null`**: Makes all globally enabled skills available (default fallback).
- **`[]` (empty list)**: Disables all skills for this specific agent.
- **`["skill-name"]`**: Makes only the explicitly specified skills available.

This field is a discovery and activation allowlist; a listed skill's `allowed-tools` frontmatter is compatibility metadata only and never filters the agent's tools. Use `tool_groups` to define the agent's baseline tools.

The same semantics apply to `subagents.agents.<name>.skills` and `subagents.custom_agents.<name>.skills`: omitted or `null` exposes all enabled skills, `[]` exposes none, and a list limits discovery and activation. A skill's `allowed-tools` declaration never removes baseline tools; it is compatibility metadata for other agent frameworks.

`LocalSandboxProvider` enforces this filesystem view through its managed virtual
path mappings only. Explicit per-Agent skill policies therefore fail closed when
`sandbox.allow_host_bash` is enabled, because host subprocesses can bypass those
mappings. Keep host bash disabled (the default), or use AIO/provisioner/E2B when
shell access and filesystem isolation are both required.

### Title Generation

Automatic conversation title generation:

```yaml
title:
  enabled: true
  max_words: 6
  max_chars: 60
  model_name: null  # null = fast local fallback; set a model name to use LLM title generation
```

### GitHub API Token (Optional for GitHub Deep Research Skill)

The default GitHub API rate limits are quite restrictive. For frequent project research, we recommend configuring a personal access token (PAT) with read-only permissions.

**Configuration Steps**:
1. Uncomment the `GITHUB_TOKEN` line in the `.env` file and add your personal access token
2. Restart the DeerFlow service to apply changes

### Telegram Bots

The `telegram_bots` section gives each person a bot of their own, connected in the
web app. With no such section nothing about Telegram runs. The Compose bundle renders
the section by itself and documents its `.env` keys ([bundle README](../../deploy/compose/README.md#telegram-bots)).
Anywhere else, the Gateway starts a supervisor for the section, which polls only when
all of these hold, and otherwise logs one `telegram:` line saying why:

- `enabled` is true and authentication is on.
- `channel_connections.enabled` and `channel_connections.require_bound_identity` are true.
- `HARTMESH_PROVIDER_KEYS_SECRET` is set, 32 characters or longer.
- `run_events.backend` is `db`.
- The Gateway runs one worker.

An extension that contributes middleware is not checked at start. Bots then poll and
every turn fails before the model, because such a run cannot be proved.

This is separate from `channels.telegram`, the deployment-wide bot described under IM
channels in the root README.

## Environment Variables

DeerFlow supports environment variable substitution using the `$` prefix:

```yaml
models:
  - api_key: $OPENAI_API_KEY  # Reads from environment
```

**Common Environment Variables**:
- `OPENAI_API_KEY` - OpenAI API key
- `ANTHROPIC_API_KEY` - Anthropic API key
- `DEEPSEEK_API_KEY` - DeepSeek API key
- `MIMO_API_KEY` - Xiaomi MiMo API key
- `NOVITA_API_KEY` - Novita API key (OpenAI-compatible endpoint)
- `OPPER_API_KEY` - Opper API key (OpenAI-compatible endpoint)
- `NVIDIA_API_KEY` - NVIDIA API key for hosted or self-hosted NIM endpoints
- `TAVILY_API_KEY` - Tavily search API key
- `BRAVE_SEARCH_API_KEY` - Brave Search API key for `web_search` and `image_search`
- `SERPER_API_KEY` - Serper (Google Search/Images API) key for `web_search` and `image_search`
- `SERPER_BASE_URL` - Optional operator-controlled Serper-compatible base URL for both tools; each tool's `base_url` takes precedence. The provider key is sent to the configured host in `X-API-KEY`, never a query parameter. See [Serper endpoints](#serper-endpoints).
- `EXA_API_KEY` - [Exa](https://exa.ai) key for `web_search` and `web_fetch`
- `EXA_BASE_URL` - Optional operator-controlled Exa-compatible base URL for both Exa tools; each tool's `base_url` takes precedence. See [Exa endpoints](#exa-endpoints).
- `SERPLY_API_KEY` - [Serply](https://serply.io) key for `web_search` (Google Search, plus Google News and Google Scholar via `vertical`)
- `GROUNDROUTE_API_KEY` - GroundRoute meta-search API key for `web_search` and `web_fetch` (routes across Serper, Brave, Exa, Tavily, Firecrawl, Perplexity with gain-share pricing)
- `SOFYA_API_KEY` - [Sofya](https://sofya.co) key for `web_search` and `web_fetch`
- `SPECSTREAM_API_KEY` - [SpecStream](https://specstream.ai) key for `web_search` and `web_fetch`
- `UNBROWSE_API_KEY` - [Unbrowse](https://unbrowse.ai) key for `web_fetch`
- `YDC_API_KEY` - You.com Search API key for `web_search` (optional: without it the provider uses You.com's keyless free-tier endpoint)
- `BROWSERLESS_TOKEN` - Browserless token for `web_fetch` (Browserless provider) and `web_capture`, sent as the `token` query parameter (required by Browserless Cloud and by a self-hosted instance started with `TOKEN`)
- `DEER_FLOW_PROJECT_ROOT` - Project root for relative runtime paths
- `DEER_FLOW_CONFIG_PATH` - Custom config file path
- `DEER_FLOW_EXTENSIONS_CONFIG_PATH` - Custom extensions config file path
- `DEER_FLOW_HOME` - Runtime state directory (defaults to `.deer-flow` under the project root)
- `DEER_FLOW_CREDENTIALS_KEY` - At-rest encryption key(s) for stored credentials; comma-separate to rotate. See [Credentials encryption key](#credentials-encryption-key-deer_flow_credentials_key)
- `DEER_FLOW_SKILLS_PATH` - Skills directory when `skills.path` is omitted
- `GATEWAY_ENABLE_DOCS` - Set to `false` to disable Swagger UI (`/docs`), ReDoc (`/redoc`), and OpenAPI schema (`/openapi.json`) endpoints (default: `true`)

Search, fetch and capture providers treat an example value that `.env.example` ships (such as `your-jina-api-key`, matched exactly) as unset, in `config.yaml` and in the environment alike: a keyless provider such as the Jina Reader uses its free tier, and a provider that needs a key reports it missing. Any other value is sent as written, so a self-hosted token you chose keeps working. Browserless reads `BROWSERLESS_TOKEN` only when its `token` field is omitted, so a blank or placeholder `token` is not replaced by the variable. `make doctor` applies the same rules and names the variable or field that still holds a placeholder, including `JINA_API_KEY` and `YDC_API_KEY` for the keyless providers.

## Backend dotenv selection

Set `DEER_FLOW_ENV_FILE` in the backend process environment **before startup**
to load one explicit UTF-8 dotenv file instead of default dotenv discovery.
Use an absolute path for launches from unrelated directories. Relative paths
are resolved against the backend process working directory, not the YAML file,
project root or this documentation's directory. No automatic `ENV` profile
naming or config-relative dotenv lookup is added.

Existing process variables, including empty values, take precedence. An unset
selector keeps the existing default lookup; a set but empty selector, missing
file, directory or unreadable file raises an actionable startup error without
printing file contents. An empty **file** is valid and loads no defaults.
Explicit selection also raises when `PYTHON_DOTENV_DISABLED` is `1`, `true`,
`t`, `yes` or `y` (case-insensitive), even for an empty file. Unset either option
to resolve the conflict. Without a selector, python-dotenv's normal disable
behavior is unchanged. Restart after changing the selector or file contents.

`DEER_FLOW_CONFIG_PATH` continues to select YAML independently. For example,
from `backend/`:

```bash
DEER_FLOW_ENV_FILE=/srv/deer-flow/stage.env DEER_FLOW_CONFIG_PATH=/srv/deer-flow/stage.yaml make gateway
```

This option covers backend Python startup (including auth and `debug.py`). It
does not change shell launcher, Docker Compose or frontend dotenv handling;
values already injected by those layers remain process variables and win.
For containers, explicitly pass the selector and mount the selected file at a
container-visible path. Database, runtime-home, storage and tenant isolation
must be configured separately; selecting a dotenv file does not provide them.


## Production Compose env files

Set `DEER_FLOW_COMPOSE_ENV_FILE` in the launcher environment to select a
production dotenv file for `make up`, `make down`, and direct
`./scripts/deploy.sh build|start|down` calls:

```bash
DEER_FLOW_COMPOSE_ENV_FILE=/srv/deer-flow/stage.env make up
```

Relative paths are resolved from the checkout root. The production launcher
passes the same file to Compose's `--env-file`, the Gateway and provisioner
`env_file` entries, the secret-resolution probe, and optional build-extra
discovery. It never sources the file as shell code. An explicit missing,
directory, or unreadable selector fails before Docker is invoked for startup
or build. `make down` can still stop the stack if the selected file was removed.
An unset or empty selector preserves the optional repo-root `.env` default.

For direct Compose calls, use an absolute path and provide both selectors:
`--env-file` controls interpolation; service `env_file` controls container
variables.

```bash
DEER_FLOW_COMPOSE_ENV_FILE=/srv/deer-flow/stage.env \
  docker compose --env-file /srv/deer-flow/stage.env \
  -f docker/docker-compose.yaml config
```

Existing shell variables retain Compose's precedence. Set
`DEER_FLOW_CONFIG_PATH`, `DEER_FLOW_EXTENSIONS_CONFIG_PATH`, and
`DEER_FLOW_HOME` in the shell or in the selected file when choosing different
configuration and state locations; unset, they default to the checkout's
`config.yaml`, `extensions_config.json` and `backend/.deer-flow`. The launcher
creates the runtime home, persists generated secrets there and seeds missing config
files before Compose runs, so it reads these keys the way Compose does and
exports the absolute paths. It resolves a relative path from the checkout root;
direct Compose calls would resolve it from `docker/`. This is a production
Docker file-selection option. `make start` uses
the local
`serve.sh --prod` launcher, and `make docker-*` uses Docker development; those
commands keep their repo-root `.env` handling.
`frontend/.env`, project/container names, database separation, and tenant
isolation are not changed. Stop an existing stack before switching its profile.
Keep credential-bearing profiles outside the checkout or in local Git exclusions.
`DEER_FLOW_ENV_FILE` remains the separate backend Python dotenv selector.

## Configuration Location

The configuration file should be placed in the **project root directory** (`deer-flow/config.yaml`). Set `DEER_FLOW_PROJECT_ROOT` when the process may start from another working directory, or set `DEER_FLOW_CONFIG_PATH` to point at a specific file.

## Configuration Priority

DeerFlow searches for configuration in this order:

1. Path specified in code via `config_path` argument
2. Path from `DEER_FLOW_CONFIG_PATH` environment variable
3. `config.yaml` under `DEER_FLOW_PROJECT_ROOT`, or under the current working directory when `DEER_FLOW_PROJECT_ROOT` is unset
4. Legacy backend/repository-root locations for monorepo compatibility

## Security Notes
### Sandbox Isolation and the Docker Socket (DooD)

DeerFlow executes agent-generated shell/code through a configurable sandbox
(`sandbox.use` in `config.yaml`). The isolation guarantees differ by mode, and
one mode requires mounting the host Docker socket. Understand the trade-offs
before exposing an instance to untrusted input.

| Mode | `config.yaml` | Host Docker socket | Isolation |
|------|---------------|--------------------|-----------|
| `local` (default) | `deerflow.sandbox.local:LocalSandboxProvider` | Not mounted | Commands run **inside the gateway container** on its filesystem. Not a strong boundary — `allow_host_bash` is `false` by default and should stay off for untrusted workloads. |
| `aio` (pure DooD) | `deerflow.community.aio_sandbox:AioSandboxProvider` (no `provisioner_url`) | **Mounted** (opt-in overlay) | Sandbox containers are started via the host Docker daemon. |
| `provisioner` (Kubernetes) | `AioSandboxProvider` + `provisioner_url` | Not mounted | Sandbox pods are created through the provisioner's K8s API over HTTP. Strongest isolation. |

#### The Docker socket is host root

Mounting `/var/run/docker.sock` into a container grants that container
**root-equivalent control of the host**: anything able to reach the socket can
start a new container that bind-mounts the host filesystem and escape. This
matters for DeerFlow because the gateway executes model-generated commands, so a
prompt injection or any in-container code-execution primitive could pivot to the
host through the socket.

To keep this off the default attack surface:

- The host Docker socket is **not** mounted by the default Compose stack. It is
  added only for `aio` mode through the opt-in `docker/docker-compose.dood.yaml`
  overlay, which `scripts/deploy.sh` and `scripts/docker.sh` append
  automatically when `detect_sandbox_mode()` returns `aio`.
- Prefer **provisioner/Kubernetes mode** for multi-tenant or internet-exposed
  deployments — it isolates sandboxes without handing the gateway the host
  daemon.
- If you must use `aio`/DooD, treat the host as part of the gateway's trust
  boundary: run it on a dedicated host, and consider a scoped Docker API proxy
  instead of the raw socket.

> Note: the gateway bind-mounts `$HOME/.claude` and `$HOME/.codex` (read-only)
> for CLI auto-auth in **all** modes. These hold long-lived CLI credentials;
> scope or omit them when the gateway runs untrusted workloads.

### CLI Credential Mounts (Claude Code / Codex / MiniMax Code)

DeerFlow can reuse your Claude Code / Codex CLI subscription login as a model
provider (`ClaudeChatModel`, the Codex provider) or for ACP agents that run the
CLI in-container. The Compose stack used to bind-mount the **entire** `~/.claude`
and `~/.codex` directories (read-only) into the gateway container in **every**
configuration — exposing not just credentials but full conversation history,
per-project session data, and global CLI config. A gateway compromise (prompt
injection, tool/MCP misuse, RCE) would leak all of it.

These directories are **no longer mounted by default**. Supply CLI credentials
with the least exposure that fits your setup:

| Need | How | Exposure |
|------|-----|----------|
| Claude model provider | env `CLAUDE_CODE_OAUTH_TOKEN` / `ANTHROPIC_AUTH_TOKEN` (via `.env`), or `CLAUDE_CODE_CREDENTIALS_PATH` → a single mounted `.credentials.json` | none / one file |
| Codex model provider | env `CODEX_AUTH_PATH` pointing at a single mounted `auth.json` | one file |
| ACP agent | the adapter's own auth — many ACP adapters take an env API key (e.g. `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`) and need no mount; use the opt-in `docker/docker-compose.cli-auth.yaml` overlay only if your adapter reads the full CLI config dir | none / full dir |

The Gateway credential loader checks environment variables **before** the
default credential files, so the env-token paths need no bind mount at all. ACP
adapters authenticate independently of DeerFlow via their own documented env —
for example the common `claude-code-acp` adapter starts as
`ANTHROPIC_API_KEY=… claude-code-acp` and honors `CLAUDE_CONFIG_DIR` to redirect
its config directory, so it needs no `~/.claude` mount at all. Prefer the
adapter's documented env auth, and reach for the
`docker-compose.cli-auth.yaml` overlay only as a fallback for an adapter that
genuinely reads the full CLI config directory.

An embedded `DeerFlowClient` uses the `acp_agents` settings it loaded at
construction for both the `invoke_acp_agent` tool and its system prompt.
After changing these settings, create a new client to pick up the new agent
list. Calling `reset_agent()` rebuilds the graph with the same client settings.

MiniMax Code is a native ACP agent, so it does not need an adapter. For local
Gateway runs, install it with `npm install --global @minimax-ai/code`, run
`mcode login`, and configure `acp_agents.mcode` with `command: mcode` and
`args: ["acp"]`. The executable and its authenticated runtime must be available
inside the Gateway environment; a host-only installation is not visible to a
Docker container. DeerFlow forwards enabled MCP servers to the MCode session.
Leave `auto_approve_permissions` disabled for untrusted tasks, and enable it
only when the agent is expected to edit files or run commands for a trusted
task.

Pi can run as an external coding agent through the community `pi-acp` adapter.
The adapter launches the separate `pi` executable, so install both packages in
the Gateway environment before starting DeerFlow. `pi-acp` currently requires
Node.js 22+ and pi 0.81.0+:

```bash
npm install --global @earendil-works/pi-coding-agent
npm install --global pi-acp
```

Configure pi's model provider and API key separately for the user that runs the
Gateway. For interactive providers, start `pi` in that same environment, then run
`/login` in Pi's terminal UI and select your provider. Alternatively, provide the
provider's documented environment variables. The `pi` executable and its credentials must
be available inside the Gateway container; installing or authenticating them
only on the Docker host is not sufficient.

```yaml
acp_agents:
  pi:
    command: pi-acp
    args: []
    description: Pi coding agent for repository tasks and code generation
    auto_approve_permissions: false
```

Node.js, `pi-acp`, and `pi` must be available on the Gateway process's `PATH`. When
the Gateway runs in Docker, install them inside the Gateway image or container.
Pi executes its filesystem and shell tools directly in its working environment.
`auto_approve_permissions` only controls permission requests sent through ACP;
leaving it disabled does not sandbox these direct operations. Run untrusted Pi
tasks in an independently isolated process, container, or VM with only the
required files, credentials, and network access. Keep
`auto_approve_permissions` disabled for untrusted tasks. Alternatively,
set `command: npx` and `args: ["-y", "pi-acp"]` to fetch the adapter on demand;
this requires `npx` on the Gateway's `PATH` and may require network access at
startup. Preinstalling the adapter lets deployment tooling control its version
without fetching it during an invocation.


## Best Practices

1. **Place `config.yaml` in project root** - Set `DEER_FLOW_PROJECT_ROOT` if the runtime starts elsewhere
2. **Never commit `config.yaml`** - It's already in `.gitignore`
3. **Use environment variables for secrets** - Don't hardcode API keys
4. **Keep `config.example.yaml` updated** - Document all new options
5. **Test configuration changes locally** - Before deploying
6. **Use Docker sandbox for production** - Better isolation and security

## Troubleshooting

### "Config file not found"
- Ensure `config.yaml` exists in the **project root** directory (`deer-flow/config.yaml`)
- If the runtime starts outside the project root, set `DEER_FLOW_PROJECT_ROOT`
- Alternatively, set `DEER_FLOW_CONFIG_PATH` environment variable to custom location

### "Invalid API key"
- Verify environment variables are set correctly
- Check that `$` prefix is used for env var references

### "Skills not loading"
- Check that `deer-flow/skills/` directory exists
- Verify skills have valid `SKILL.md` files
- Check `skills.path` or `DEER_FLOW_SKILLS_PATH` if using a custom path

### "Docker sandbox fails to start"
- Ensure Docker is running
- Check port 8080 (or configured port) is available
- Verify Docker image is accessible

## Examples

See `config.example.yaml` for complete examples of all configuration options.


## Customer administration

`customer_administration` contains three strict Boolean fields, each defaulting
to `false`: `plugin_management`, `local_skill_management`, and
`local_mcp_management`. The runtime captures a detached policy at initialization.
Changing delegation or approved definitions requires restarting every hosting
runtime. An admitted mutation settles its existing drained write and cache tail;
policy edits do not retroactively cancel it. No HTTP permission setter is provided.

Delegation is a prerequisite alongside attributed private-owner authority for
local skills, administrator authority for plugin/local MCP management, ownership
and optional resource visibility checks. It never enables arbitrary plugin installation.
Plugin management is supported only by installed, explicitly declared management
contributions or contributed routes using the common host guard; unknown host
support remains denied. Plugins execute trusted operator-installed code, outside
any code isolation boundary. Business tools and enabled skill execution do not
require administration delegation.

Private skill writes require an actual owner-scoped store and reject linked
writable roots, packages, history and state files. Private reads/history/exports
remain available to their authenticated owners when delegation is disabled. A
server-authored private-owner grant admits ordinary users without broad admin
authority; PAT credentials remain denied. Linked operator packages can
still be read. A signed-in administrator can switch a bundled public skill on or
off for the entire deployment through **Settings → Skills → Provided**, independent
of private skill delegation. The switch updates the shared `extensions_config.json`
and enabled skill projection. A private copy retains its owner’s preference while
the deployment and source enablement limits apply. Global skill reload, global MCP
cache reset, and managed integration installation use operator tools.
Skill drafts and Shared archives remain inert until explicit,
authorized installation.

Local MCP admission validates the final merged definition under its existing
configuration lock. Creation, launch changes, and activation require both
`local_mcp_management: true` and a complete matching entry in
`approved_local_mcp_definitions`:

```yaml
customer_administration:
  plugin_management: false
  local_skill_management: false
  local_mcp_management: true
approved_local_mcp_definitions:
  - type: stdio
    command: /opt/provider/bin/approved-mcp
    args: [--mode, readonly]
    env: {}
    cwd: null
```

Approval matches command, arguments, environment and working directory exactly;
launcher validation still applies. Deployment environment placeholders are
resolved before comparison; personal definitions remain literal. Transport aliases
and omitted/empty transport use the same effective classification as the runtime.
Unknown local launch fields cannot acquire approval. An unchanged existing launch
is preserved while a remote sibling changes. Disabling/removing it requires
delegation; activating it again requires exact approval. Bundled metadata and
caller-supplied markers never confer source approval. Remote HTTP/SSE owner
preferences retain their existing authentication and network rules.

Policy and attributed management authority travel only in typed, ephemeral host
context, never caller mappings or persisted role metadata. Personal access tokens
do not regain admin privileges through workers or nested SDK calls. Background
MCP notification runs and durable subagent batches remain non-administrative
because their durable records retain no trusted originating management grant.
Batch assembly and execution bind denied management explicitly, including after
recovery; stored `user_role` or an ambient request cannot restore a grant. Owner-attributed scheduled/channel/internal runs still require active delegation
and their existing trusted admission with a freshly resolved owner account; persisted
role metadata grants no authority. PAT route admission excludes scheduling APIs.

AIO/provisioner skill projections are copied into read-only sandbox mounts;
canonical provider roots stay outside writable sandbox storage. The host-backed
`LocalSandbox` runs commands with host privileges and cannot enforce that same
filesystem isolation. Use an isolated sandbox when claiming provider-only
canonical filesystem protection. Operators still control configuration, package
sources, startup/bootstrap accounts and role assignment through deployment tools.

This configuration addition advances `config_version` to 52. There is no database
schema change or customer data migration.

Project memory extraction is disabled for existing/new legacy projects until
explicitly enabled through their memory API. This does not enable project pages
in the HartMesh frontend. Plugin-owned projects need their own storage adapter.
