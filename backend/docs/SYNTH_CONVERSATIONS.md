# Conversations with a synth

## Who reads one

A person reads a conversation bound to a synth while all of these hold: their
account is on, they have access to the synth, the synth is `active` or
`suspended`, the thread still exists, and they have a row in
`agent_conversation_participants` without `left_at`. For a conversation of kind
`assignment` access is enough. Who started it (`requester_id`), whose runs it
holds (`runs.user_id`), whose thread row it is (`threads_meta.user_id`), who owns
the synth and who is an administrator decide nothing.

The rule is written once, in `AgentConversations`:

| Function | For |
| --- | --- |
| `clause` | Lists, before pagination; `assignments=False` leaves out assignments' conversations |
| `open_to` | Rows of a person that name a thread, such as the runs they requested |
| `open_threads` | The same for a page that is already read |
| `allowed` | One thread |
| `locked_permission` | One thread, under the synth's row lock, for a change |

Routes under `/api/threads/{thread_id}` ask it in `AuthMiddleware`, before
anything else, and answer a person outside the conversation byte for byte as an
unknown one. Routes whose thread is in the body, or is found from a run, ask it
themselves. Streams ask it before every chunk.

On a host that offers synths, an id the host keeps nothing of (no thread row, no
run, no checkpoint) gets that same answer, and so do a run no one has and the
`conversations/{thread_id}/instance` lookup of a thread the person may not read;
otherwise a person could tell an unknown conversation from one they are not in.
Four writes are left out, run creation, an upload, the workspace prewarm and
`PUT .../goal`, and one read, `GET .../uploads/limits`, which answers the global
limits only, because a page or a client names a new chat's id before the host
keeps it; every other read of an unknown id gets the same answer too; a deleted synth conversation keeps its binding, so it is still refused. A
token gets its 403 only for a conversation its person reads.
`tests/test_conversation_read_rule.py` walks every route of the Gateway; a new
route that names a thread or a run is tested or listed there.

`POST /api/threads/search` leaves assignments' conversations out when it lists
and keeps them when it has a `query`.

## The people in it

`conversation_people.py` in the harness adds a person, takes one out and ends a
conversation; `app/gateway/conversation_people.py` words the refusals and gates
the routes. Every change locks the thread's row and then the synth's, and asks
the read rule again under those locks.

While a branch is being made it takes nobody and no file (`storage-busy`): its
reservation is a checkpoint write marked `branch_being_made`.

A **current participant** has a row without `left_at`, and their seat is not
released. A person whose account is off, or whose access was removed, still
counts, because their conversations come back.

- **Add**: any reader adds a person who has access and whose account is on, also
  while the synth is paused or has no owner.
- **Leave** takes `goal_thread_lock`, tries to take the thread's reservation and
  counts under the row locks. While another current participant remains it sets
  `left_at` with or without the reservation. The last one deletes the
  conversation, only with it, and otherwise gets the 409 of a reserved thread.
- **Delete** is refused with `not-alone` while another current participant
  remains, before the reservation and again under the locks.
- The Gateway's maintenance pass deletes every `conversation` and `telegram`
  conversation that has a participant row and no current participant. One with
  no row at all is kept: only the upgrade leaves one.

The binding and the participant rows stay as a tombstone.

**Pin and archive** are each person's own, `pinned` and `archived` on their
participant row; a re-add clears both. `PATCH /api/threads/{thread_id}` takes
`deerflow_pinned` and `deerflow_archived` out of the body and writes them there,
and a body with only these keys leaves the thread row alone. Every answer that
returns a synth's thread carries the caller's own two values under those keys,
and the thread list orders and filters by them (`ThreadMetaRepository.own_marks`,
also read by the message search). The thread's stored keys are not read for a
synth's thread. An assignment's conversation has no row: either key answers
`assignment-conversation`.

## What a reader may do

| | Needs besides the read rule |
| --- | --- |
| Reading, marking read, rating | Nothing |
| Sending, run inputs, goal, compaction, branching, files | The synth is `active`, and the kind is not `assignment` |
| Renaming (`POST .../state` with only `title`, `PATCH`) | The kind is not `assignment` |
| Any other `POST .../state` | Answers 501 |
| Stopping a reply | Nothing; in an assignment's conversation the run's requester or the owner |
| Taking a running reply back (`rollback`) | The reply answers the caller |

## Who sent a message

At admission the Gateway writes `sender_id` and `sender_name` into every visible
human message of a synth's run; a caller cannot set them. A run input is stamped
when it is accepted. A message without a stamp was sent by the requester of the
run its journal event names; a copied one names no run here and has no sender.

Only its sender edits a message or has it answered again. The preparation routes
refuse it, and so does run admission (`message_senders.require_own_changes`),
because a run carries its checkpoint, its message ids and the run it replaces
itself. A replay is admitted only where everything it takes back is the caller's,
and is asked again inside the thread's admission lock. A run's input may hold a
person's messages, the title and a goal, and no other state.

## What does not leave it

A run request on a synth's thread that carries references is refused, and
`read_conversation` and the file tools of an ordinary chat find nothing in one. A
conversation with a synth is not published. One published before stays readable,
removable and continuable: continuing makes a new conversation whose only
participant is the person who continues.
