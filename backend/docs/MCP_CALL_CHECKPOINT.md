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

The checkpoint does not cover local stdio servers or arbitrary traffic from
sandbox commands. Keep observations out of prompts, tool artifacts and traces.
See `tests/test_mcp_call_checkpoint.py` for loopback examples.
