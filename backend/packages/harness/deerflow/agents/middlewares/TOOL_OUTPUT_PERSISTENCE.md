# Host tool-output publication

Host and sandbox outputs share a filename helper whose fixed-length SHA-256
suffix hashes the raw call ID and UTF-8 content with an explicit ID-length
boundary. Repeating the same call ID and content reuses one path; changed content
or distinct raw IDs use distinct paths, including missing IDs and IDs that would
collide after sanitization. Provider IDs never appear directly in filenames.

For host storage and non-mounted sandboxes, filename hashing stays inside the
write failure boundary. Invalid UTF-8 text or call IDs return `None` before
file publication, allowing the tool wrappers to use the configured inline fallback.

`_externalize` creates a unique sibling `.tool-output-*.tmp` with exclusive
creation (`open(..., "x")`) requesting mode `0o666`. Effective permissions follow
the process umask and any filesystem default ACL; without a default ACL the mode
is `0o666 & ~umask`. The writer never reads or changes the process-wide umask.
This matters when a mounted sandbox reads the output under a different UID.
It also passes `newline=""`, so
the file holds exactly the bytes of the stamped blob ref on every platform;
Windows text mode would write CRLF, and restore discards a file whose size or
digest does not match.

Blob recovery uses the same exclusive sibling creation in binary mode, subject
to the recovering Gateway's umask and filesystem default ACL. It flushes, fsyncs and
closes the complete file before replacement. A missing or mismatched local
copy therefore does not become fixed-mode `0600` solely because it was restored;
the same ordinary creation policy applies. Digest-matching local files are reused
without changing their permissions.

The writer closes its file before atomically replacing the deterministic final
path. Concurrent publishers of identical output can safely reuse that path;
different output retains its own path. Ownership starts only after exclusive
creation succeeds: a collision or creation failure must not remove another
writer's pending file. An observed `OSError` or `UnicodeEncodeError` cleans only
this invocation's temp and leaves previously published content intact.

When blob storage is enabled, blob publication follows host publication. If the
blob encoding or write fails, that message uses the safety-limited inline fallback and does
not advertise the host path. It also must not unlink the deterministic final
path: a concurrent publisher may already have replaced it and durably
checkpointed that content. Remove published files only as part of inactive
thread-data maintenance.

## Client ownership

The sandbox and output middleware share one scope for each tool invocation.
The scope remembers the actual producing AIO client. When thread data is
unmounted, an oversized search result needs the authorized user and thread
acquisition path even on the first tool call or with only a checkpoint ID.
The budget middleware publishes a new sandbox ID through the graph reducer
so a later `read_file` can open the result. A checkpoint with a missing,
empty or null ID accepts its first binding. Concurrent initializers must agree on
the same ID. Small and truncation-only results do not start a sandbox.

A running provider determines mount visibility.
On a cold start the configured mount override wins, with local AIO mounted
and provisioner AIO unmounted by default. Host publication needs no provider
startup. Unmounted AIO starts only after authorization. For a first async
output, a worker handles startup and the main loop can finish registering
the installed provider's shutdown handlers after the worker drains.
Ordinary async tools keep their loop-bound constructors. Denied access and
failed writes keep the inline fallback without a host reference. A standalone
host can operate without a configuration file. If a previously loaded
configuration disappears, keep the result inline.

Resident output paths come from the current execution. They have no host
copy for publication or blob recovery.

An execution owner keeps its existing lease. Otherwise `sandbox/tool_lease.py`
holds the client through output validation and the end of the graph, including
stream close and errors. Standalone middleware calls release on return. On a
LangGraph upgrade, check the dispatcher and Pregel loop exit stack against
`tests/test_lazy_aio_skill_projection.py`. The stack and each active call hold
one reference so cleanup can run in either order. When middleware creates
the owner for a direct graph with a mutable context, graph exit covers
both local and remote leases, including errors before the first tool.
When resuming at the tools node skips agent
setup, the first tool registers cleanup on the new graph. A standalone call
that reuses a completed graph context gets its own lease and isolated skill
view. An owner supplied by the caller retains its outer cleanup boundary.
A failed tool lookup leaves the graph's shared binding in place until the
last holder finishes. Each admitted AIO tool also borrows its exact client.
Reacquiring a sealed client can drop that tool's
borrow while sibling calls still prevent teardown.

Cancellation signals only this call's commands. A cancelled executor await
can leave a running worker behind. The scope observes thread submissions on
the current event loop and propagates each submitting tool's context into
thread workers. Workers already waiting when the first client arrives join
the lease before the tool receives that client. Workers can use it
across middleware, custom tools, child tasks and nested runnables. Only
LangChain's tool-end and tool-error callbacks can offload telemetry without
implicitly borrowing that client. The observer checks the dispatch coroutine
and event name. If the hook is absent, wait for the worker. An explicit
acquisition in a worker always counts. Retest both inline and concurrent
callbacks when upgrading LangChain. The scope drains admissions and
workers before release and rejects late acquisitions. Abort runs
in the AnyIO thread pool so a busy default executor cannot queue it behind
the work being stopped. Release uses a separate pool so an acquisition that
holds the same lock can still use the loop's default executor. Terminal
callbacks that request the default executor also run in a separate pool,
leaving capacity for cancellation and tracing cleanup.

## Sandbox-owned storage directory

A mounted sandbox can replace `outputs` or `outputs/<storage_subdir>` with a
symlink. On POSIX, `_StorageDir` opens both levels with `O_NOFOLLOW` and
names files relative to that descriptor. Search-only handles (`O_PATH` on
Linux and `O_SEARCH` on macOS) allow publication with directory mode `0300`.

Publication falls back inline if a directory is linked. Recovery skips that
directory. One handle covers inspection, restored writes and mismatch cleanup,
so replacing the directory during a blob read cannot redirect a later step.
Before returning a path, publication reopens both levels and checks the
directory identity and file type. A detected change keeps the result inline.
Recovery opens existing files with `O_NONBLOCK` and reads only regular files.
A restore replaces a final symlink or named pipe without reading through it.
If verified bytes are unavailable, recovery tries to unlink the mismatched
entry, including a final symlink, without touching its target. Recovery
rechecks the file identity, type and timestamps after blob access so that
a replacement published during that access survives a failed restore.
The final metadata check and unlink are separate system calls. A writer
can still race that last check.

Windows lacks `dir_fd` support. Path checks reject links and junctions before
each directory is used. Rechecking the directory identity after a blob read
detects a replacement. A race remains if a path changes after the check.

## Structured tool results

`type=json` payloads count toward the configured text budget, including results
that also carry media or other non-text blocks. Externalization saves the full
text/JSON rendering and replaces that portion with a synopsis; other blocks stay
in the result for providers that support them. Historical results use the same
configured fallback. Disabled budgets, raised limits and tool exemptions apply
before provider normalization. Pure text/media results without JSON retain their
existing pass-through behavior.

## Bash exit marker

The subagent executor prefers an integer `deerflow_tool_meta.exit_code` stamped
by the tool producer (`source: tool_return`), so command output that prints an
exit marker cannot override the provider's execution result. Older checkpoints
and plain-string providers retain the fallback: a trailing `Exit Code: N` or a
whole-output `Command exited with code N`, then metadata/native status when no
marker exists. A model-visible rewrite of a `bash`/`bash_tool` result keeps the
original trailing marker last for this compatibility path: the preview
re-appends it after the `Access:`
footer, and the storage-unavailable fallback reserves it from `max_chars` like
sandbox truncation. The local marker regex mirrors
`sandbox.tools._BASH_EXIT_MARKER_TAIL_RE` and a test pins them together. The
persisted output is the original bytes; other tools are not rewritten.

## Unclean shutdown

SIGKILL, OOM termination, and host failure bypass exception cleanup and can leave
unique temporary files. There is no automatic stale-temp sweeper. These internal
files are excluded from workspace-change and delivery scans; `keep_recent_writes`
elides model-visible messages and does not prune files.

Remove `.tool-output-*.tmp` leftovers during thread-data maintenance only when all
Gateway processes writing the shared storage are stopped, or when deleting the
corresponding inactive thread's data. Age alone cannot prove a writer is dead,
especially across workers or shared mounts, so publication must not delete other
writers' files based on a TTL.

## Model-bound write elision

`wrap_model_call` can elide successful `write_file` content only in model
requests after a later successful same-path `read_file`, `write_file`, or
`str_replace` (#5328); disk remains the reference. The optimization is disabled
by default because applying it after a later action rewrites an earlier request
prefix and reduces provider prompt-cache reuse (#7319). Explicitly enable
`elide_superseded_writes` to accept that trade-off. `keep_recent_writes`
preserves the newest writes. Use the shared `tool_call_args` helpers
(`pair_tool_call_results` and argument rewriting). Controls:
`elide_superseded_writes` and `superseded_write_min_chars`.

The placeholder is framework-owned text that the model can see in its own
history, so it can be imitated. `write_file` therefore rejects a payload that
*is* the placeholder rendered from `WRITE_ELISION_PLACEHOLDER_TEMPLATE`
(`constants.py`), allowing only surrounding whitespace, instead of writing a
deliverable that is ~200 bytes of placeholder (#7319). The match is
whole-payload on purpose: a substring guard would block legitimate edits to
this repository, whose `constants.py` and docs quote the template verbatim.
Rendering and rejection derive from that one constant so they cannot drift.
The character count must be an ASCII non-negative integer. A document beginning
with the same prefix, including a quoted placeholder followed by more content,
is allowed.

Both sync and async `write_file` calls reject the placeholder before sandbox
initialization, including when the sandbox provider is unavailable.

This rejection applies only to `write_file`; `str_replace` does not validate
`new_str` against the placeholder template.
