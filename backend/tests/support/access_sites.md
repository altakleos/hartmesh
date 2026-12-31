# Reading the server access inventory

`test_access_sites.py` compares [the list](access_sites.txt) to Python under
`app/` and `packages/harness/deerflow/`, excluding schema migrations. From
`backend/`, run `python tests/support/access_sites.py | diff -u tests/support/access_sites.txt -`
to see changes. Check each added or removed use against its callers. When
introducing a store, add its names, models and SQL tables to the scanner.
Keep the independent task caller groups in [task_ways.txt](task_ways.txt)
and the memory entry checks in `test_one_way_to_a_memory.py`.

Each module lists functions, classes, nested callbacks and module-level uses.
A table name means a model reference, including annotations. SQL verbs
identify literal queries. Store and helper names include references passed
as callbacks. Questions include their arguments, with the imported target
beside calls through an access alias. A question mark flags a possible
local identity comparison, including SQL filters. Repetitions count source
occurrences, including repeated references to columns in one query. This
also picks up unrelated uses such as worker lease owners and identical
method names. Their presence here confers no permission.

## When the caller has already checked

| Helper or store | Who supplies the authority |
| --- | --- |
| Memory router's `_get_memory_or_501` | Get, reload, export and status resolve the request owner and call `memory_of_person` for the selected agent. Account export's `memory_export_document` calls it for the exporting account. |
| `memory_search._by_name` | `search_memories` checks the person and calls `_admitted` for all requested names. The nested `now` rebinds the names on both sides of the search. |
| `AgentInstances._stored_definition` | `definition` first gets the synth for the actor. Conversation, memory and work callers use the revision of the bound instance. Creation and lifecycle operations compare revisions to the recorded operation. |
| `others_tasks._found` | `OthersTasks.list` and `stop.perform` check `_owned`. The query excludes readable tasks. Stopping checks the attempt again under lock. |
| `ThreadMetaRepository._row_to_dict` | `get` calls `_check_ownership`, search applies `_scope` to the query. The route guard in `authz.require_permission` also handles ordinary chat admission through `unowned_chats.may_use`, which checks saved work and authorship before claiming an unowned id. |
| `run_output._read_owned.read` | `_read_owned` has the route's thread check, channel owner and run admission. Its event read carries that owner. |
| `files._existing_regular_file`, `shared._own_file_source` | `get_file` and `_publish` pass `acting_user_id`, which resolves a trusted internal owner or the effective user. |
| `files._keepable_source` | `keep_thread_file` requires an existing admitted thread. `shared._publish` gets that thread for the acting user before copying its file. |
| `uploads._list_uploaded_files_for_thread`, `artifacts._load_editable_artifact` | `list_uploaded_files` and `update_artifact` use the thread read and write owner checks respectively. |
| `conversation_file_home._shown` | `agent_artifact` and `read_agent_presented_file` use its inspection of the showing conversation. Only the directory changes. Direct assignment routes open an assignment area. `Area.admit` checks the synth and the specific place in the storage transaction. |
| `conversation_snapshots._reader`, `_manifest_document`, `_member_bytes_match` | `read_snapshot` and `read_collection` require thread read and Shared storage access. `_require_member` adds export. `snapshot_publication.own_snapshots` uses the publisher's id. These read published copies with their own live records. |
| `snapshot_file_response._capture_member` | `snapshot_member` requires thread read. `_prepare_owned` selects the Shared read or export wrapper. Capture verifies manifest membership and rechecks both live publications. |
| `SpaceFiles._io` | The read callback in `_read.perform` holds `registry.admitted` and runs any controller admission. Mutations use `_mutate` with separate source and destination rights. |

## Host operations

These remain listed so an additional caller or an altered query is visible.

- `ScheduledTaskService._drain_queued_run` uses `get_internal` to dispatch a queued occurrence. Claim, lease and reconciliation methods maintain the queue. A schedule page goes through the person's filtered repository calls.
- `run_input_cleanup.cleanup_abandoned_queued_uploads` compares the stage to its run before discarding abandoned input. It returns a count. Branch rollback in `threads._materialize_branch` can remove the newly reserved branch after a failed write.
- `agent_home_maintenance.repair_home_directories`, `spaces.incarnation_backfill` and `spaces.maintenance` repair existing bindings or settle interrupted file operations. They inspect storage identity and operation records without serving a file.
- `host_operations.host_delete` requires an eligible orphan under lock. The returned Home id and memory names support disposal. Account removal uses the selected account's rows for erasure. Account export is a separate reader.
- For task cleanup, worker steps, machine commands and delivery, see the host, operator, step and Telegram groups in `task_ways.txt`. A queued message still needs its delivery check.

## Limits

Names do not establish types. The scan can miss runtime-built names or
queries, shadowing, a renamed argument used only through a common method
such as `get`, and paths assembled without known helpers. It cannot prove
that a result was used, that conditions run in the correct order, or that
each branch, transaction, callback or recipient receives the right values.
Check those with behaviour tests. Examples include `test_mixed_memory_search.py`,
`test_agent_access_answers.py`, `test_chats_without_an_owner.py`,
`test_scheduled_task_repository.py`, `test_stream_frame_check.py`,
`test_agent_file_http.py`, `test_conversation_file_import.py`,
`test_shared_conversation_snapshots.py`, `test_storage_spaces_shared_access.py`
and `test_telegram_delivery_authority.py`.
