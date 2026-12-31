# Server access

Import modules from `deerflow.access`. The synth and task modules are
the existing SQL policies. Keep the following services in the call path.

| Action | Question and caller obligations |
| --- | --- |
| Personal memory | Pass the authenticated channel binding and effective-user fallback to `memory.request_owner`. Check scopes and resolve the selected agent. |
| Search by name | Use `search_memories` with the authenticated principal. It checks all names, including `memory.is_own`, `is_theirs_with` and the synth owner gate. |
| Reply memory | Use `reach.readable` and bound storage. `memory.require_binding` checks identity. Validate the live execution too. `require_audience` takes the locked relation. Keep the transaction's `person_memory.of_run` check. |
| Manage a synth | `synths.access(session, id, user_id)` returns the relation. Check the account first and use `manages` for owner operations. |
| Tasks | Use `tasks.may_read` or `may_read_task` with session, id and person. Lists use `reads` or `reads_task`. These include synth access. Check who holds the task before answering. Keep attempt authority separate. `schedules.owned_by` filters personal schedules. Restrict context modes too. |
| Open a conversation | Gateway `unowned_chats.may_use` takes authenticated identities and the existence requirement. It checks the store and proof of authorship. |
| List, stream or change bound conversations | Use `AgentConversations.clause`, `still_allowed` or `locked_permission`. These reuse `conversations.read_bound` with the binding and synth. Preserve single-record validation and recheck each stream frame. |
| Copies | Check the original when publishing. Read frozen company copies through the shared feature. `conversations.may_withdraw` checks permission, publisher or administrator, and storage. Token shares separately require the live token, original owner and incarnation. |
| Files | The registry checks the grant with `files.granted` and validates generation. For synth files use `Area.admit` in the transaction. Direct task files use task access. Items presented in a conversation follow that conversation. Copies require separate source and destination checks. |

Check [the inventory](../../../../tests/support/access_sites.md)
when adding or moving a reader, writer or permission check.
