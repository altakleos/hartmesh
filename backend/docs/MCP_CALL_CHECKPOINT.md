# Observing remote tool results

Use `deerflow.mcp.call_checkpoint.observe_calls` around an invocation that may
deliver service material to a run. Supply a synchronous, nonblocking callback.
A nested observer replaces the current callback until its context exits.
Async tasks inherit their creation context, so install an observer separately
for each receiving run and keep unrelated background work outside its scope.

```python
from deerflow.mcp.call_checkpoint import observe_calls

observations = []
with observe_calls(observations.append):
    answer = await tool.ainvoke(arguments)
```

The callback receives an immutable `CallObservation`. Keep it private.
It includes a fresh `dispatch_id`, an opaque `connection_ref`, the original
remote `tool` name and a boolean `outside`. A tool call ID can recur. Use
the dispatch ID to distinguish deliveries, and associate observations with
the work that actually receives the result. An observation alone does not
establish that a bot read the result. In particular, a background poll can
produce one even when nothing is delivered. No observer writes durable state
automatically. A callback exception cannot trigger a retry or change the answer.
An absent observation gives no assurance about a result's origin.

## Where the decisions happen

- Existing connection and principal checks run before credential use and again
  on renewal. `require_permission` uses the same tool limits as the earlier synth
  check. Only the authorized request can use its service's
  [operation rules](TOOL_DESCRIPTIONS.md).
- `wire.Exchange` classifies the final HTTP or SSE call after argument changes,
  including conversion for repeated headers. This applies to replay and remote
  task tools. Address connections always remain undescribed.
- The return path compares the complete parsed success against the rule.
  A change through an interceptor or an additional catalogue notice invalidates
  trust. The callback receives no arguments, reply, address or credential.
  Remote tool errors and protocol refusals count as outside. Local refusals,
  discovery and questions awaiting an answer produce no result observation.
  Replayed answers retain a service block when its explanation reaches the
  model. Local guidance replacing that explanation contributes no read.

The checkpoint does not cover local stdio servers or arbitrary traffic from
sandbox commands. Keep observations out of prompts, tool artifacts and traces.
See `tests/test_mcp_call_checkpoint.py` for loopback examples.

## Background results

For durable tasks, collect control calls separately. The fenced snapshot write
keeps the current tool and opaque connection reference in private driver data,
alongside the source of a still-reserved notification. Keep both out of driver
requests, public task fields and event prompts. A list or cancellation emits a
fresh observation only when it returns a stored remote error. Retry diagnostics
have a separate source, used when a degraded tracking notification delivers
the diagnostic. A cancellation notification that includes both a remote
cancellation result and a remote poll diagnostic carries both sources.
Polling alone and listings that omit the diagnostic remain unaffected.
The Gateway opts into a private notification source on new runs. Retries reuse
the task and event version. Older rows without source evidence do not
establish attribution.

## Conversation history

The Gateway records which results reached a conversation. A tool listing
can expose remote names and descriptions without returning any results.
An empty history therefore gives no assurance about all external content.
The worker collects connected calls, built-in web tools and reports from
helpers while consuming a reply. A background poll contributes only when
the work receives material from it.

The private checkpoint field follows the thread through retention and
deletion. It stores up to 96 reads and 256 associations with messages and
summaries using digests. Missing evidence for a summary or tool result and
loss at a limit leave a gap. A branch uses the selected turn. Starting
over with an empty conversation drops prior associations.

Use the reader before installing any optional rules. Older workers can
ignore or discard this field. After a rollback, treat missing coverage
as uncertain. Neither recording nor a gap changes execution or causes a
second service call.
