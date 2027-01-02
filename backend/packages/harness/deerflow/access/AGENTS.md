# Server access

Team actions use `teams.Roster` and the current policy in the same account
transaction. Check response grants independently. Scope task queries with
`team_work.readable_tasks` after account admission and before paging. Keep
unrelated resources separate. See [policy details](../../../../docs/TEAM_POLICY.md).
Keep `team_pack.read_proposal` uncached and shared with the offline report.
Only the host command `app.team_policy` may submit a review to `Deployment.apply`.

Keep [team note checks](../../../../docs/team-notes.md) separate from synth
ownership. Resolve the team from the collection and verify independent read
access before returning any text. Recheck the actor, active period, policy,
audience and exact note under lock in the transaction that writes it.
Only isolated tests supply this context and exercise writes.

Import modules from `deerflow.access`. The synth and task modules are
the existing SQL policies. Keep the following services in the call path.

| Action | Question and caller obligations |
| --- | --- |
| Personal memory | Pass the authenticated channel binding and effective-user fallback to `memory.request_owner`. Check scopes and resolve the selected agent. |
| Search by name | Use `search_memories` with the authenticated principal. It checks all names, including `memory.is_own`, `is_theirs_with` and the synth owner gate. |
| Reply memory | Use `reach.readable` and bound storage. `memory.require_binding` checks identity. Validate the live execution too. `require_audience` takes the locked relation. Keep the transaction's `person_memory.of_run` check. |
| Manage a synth | `synths.access(session, id, user_id)` returns the relation. Check the account first and use `manages` for owner operations. |
| Tasks | Use `tasks.may_read` or `may_read_task` with session, id and person. Lists use `reads` or `reads_task`. These include synth access. Use `held_by` for the holder and `question_actions` for the buttons after checking the question and work state. |
| Attempts | `tasks.just_started` acknowledges the attempt begun by this request. `may_stop_without_holding` checks the synth owner and legacy starter exception. Otherwise require the holder. Keep the execution binding and current attempt checks under lock. |
| Schedules | Use `schedules.owned_by` on rows and `record_of` on returned mappings. Restrict context modes too. For tools, recheck `may_manage_from` against the current thread. For synth launches use `may_launch` under the existing locks. Attention and time notices check both schedule ownership and `tasks.holds_task`. |
| Delivery | `tasks.may_be_told` checks external notifications, including the stricter group rule. Telegram adds `tasks.relation` to the final query through `task_relations.with_relations`. Ask `waits_for_reader` for questions and `is_told` for results. Keep route, account, link and source checks. |
| Open a conversation | Gateway `unowned_chats.may_use` takes authenticated identities and the existence requirement. It checks the store and proof of authorship. |
| List, stream or change bound conversations | Use `AgentConversations.clause`, `still_allowed` or `locked_permission`. These reuse `conversations.read_bound` with the binding and synth. Preserve single-record validation and recheck each stream frame. |
| Copies | Check the original when publishing. Read frozen company copies through the shared feature. `conversations.may_withdraw` checks permission, publisher or administrator, and storage. Token shares separately require the live token, original owner and incarnation. |
| Files | The registry checks the grant with `files.granted` and validates generation. For synth files use `Area.admit` in the transaction. Direct task files use task access. Items presented in a conversation follow that conversation. Copies require separate source and destination checks. |
| Run evidence | Pass the requester's allowlist and current authority to `conversations.evidence_scope`. For dictionary records use `record_of` when the owner field is optional and `stamped_for` when required. |
| Token shares | Join the original thread and apply `conversations.live_share` for both text and artifacts. |
| Projects | Apply `conversations.owned_by` to the project and document queries. Lock the project for memory writes. Validate the thread and the rule sender separately. |
| Runs | Match the requester with `conversations.requested_by` inside the selected conversation. For events with a missing owner use `run_scope.evidence_events` only where the enclosing run has already been verified. |
| File history | Match the current writer through `synths.library_writer` or `files.conversation_writer` before checking `files.receipt_for` against the generation and requester. |
| Shared mounts | Check the bound owner and use `files.may_mount_with` and `files.may_disclose` before making a joint mount. |
| File transfers | Apply `files.may_extend` when changing a grant and `files.may_copy` to the locked audiences when copying. Check `files.saved_by` separately for a library saver. |
| File destinations | Check `files.chat_target` or `files.home_target` against the captured destination on upload. The registry uses `closed_homes` for ordinary grants and `host_permissions` for host grants. |

Check [the inventory](../../../../tests/support/access_sites.md)
when adding or moving a reader, writer or permission check.
