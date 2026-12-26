# Model and thinking time by chat and person

The picker in the message box used to store its values in the browser. This
feature moves them to the server, separately for every participant of a chat, so
that phone and desktop agree and colleagues in a shared conversation don't
influence each other.

`WHERE_TEXT_GOES_READY` (`deerflow/config/where_text_goes.py`) enables it together
with the privacy screens. If that is false, the routes give 404, branches copy no
record and runs consult none. Server code obtains the repository from
`app/gateway/chat_model_choice.in_use(app)`, which is None then.

## Storage

Table `thread_model_choices`, primary key chat and person, repository in
`deerflow/persistence/thread_model_choices.py`:

| Column | Value |
| --- | --- |
| `model_name` | row name from the lists; null follows the default, even if that changes |
| `mode` | `flash`, `thinking`, `ultra`; null is the normal setting (the client's `pro`, which is never written) |
| `changed_at` | timestamp of the last write |

An absent record and an empty one differ. Absent: this person has not sent
anything here since the feature exists. Empty: they use both defaults.

Thread metadata was rejected as the place, since all participants can read it and
each write bumps the chat in the sidebar. Names of disabled or removed models are
retained and work again when the model returns; in the meantime a run handles them
like any unknown name. Records are deleted along with the chat or the account, and
exported as `model-choices.json`. Branching copies the record of the person who
branches.

**Initial values** for new chats are `model_name` and `mode` in the person's
`user_preferences`. The first message copies them to a record. Existing chats are
therefore independent of later changes.

**Legacy value of chat apps.** `/model` used to write `channel_model_name` to the
thread's metadata. For the owner of the conversation it is the fallback while there
is no record.

## Effect on a run

`chat_model_choice.apply` runs at the end of building the configuration in
`services.py`.

**Web.** The client distinguishes loaded, loading and failed. Only when loaded does
it send `model_name` and `mode`, and those are final for the message. `mode` is
present even if the model is the default, so the server can tell "default" from
"no statement". Without a statement the server goes through: the record; for a first
message, the initial values; the browser's old value, if the client reports one; the
default. Only absent thinking flags are filled in. An explicit effort is respected.

**Chat apps**, including Telegram bots. Messages carry no statement, hence the
record overrides the channel's configured model and flags. `/model` uses the routes
below and leaves `mode` unchanged. There is no cache.

**Unaffected:** schedules, assignments, goal continuations, extensions, API keys.

"First message" is evaluated per person (`ThreadModelChoices.holding`): somebody who
joins later has theirs still ahead, and a scheduled run in the chat doesn't use it up.
Exceptions are the author of a branch (metadata `deerflow_branch`) and conversations
from chat apps, for which it counts as past.

A record can't cause a message to be rejected. `mode` acts as a preset, below the
settings of an agent.

### Recording after a message

Following admission, `chat_model_choice.keep` may write a record. The client controls
it with `model_choice`, sent next to the run configuration rather than inside:

| `model_choice` | Result |
| --- | --- |
| both values and `chosen: true` | written, replacing any record: a deliberate selection that was still unsaved |
| both values | written if absent. In a message without a statement these are the browser's old values before the import |
| `{}` | the values resolved by the server are written if absent. No effect if the message has a statement, as in the side chat |
| missing | client from before the upgrade; its statement is written if absent |

Errors during this step are logged and the message continues. Conversations of chat
apps are skipped. Queued messages omit `chosen`, because the person may have selected
something else by the time they run. "Quick" for a model without thinking times is
written only with `chosen`.

## Client

Enabled by `chat_model_choice` in `GET /api/features`; otherwise the browser's storage
is used as in earlier releases. See `chat-choice.ts` and `use-chat-choice.ts` in
`frontend-hm/src/core/models/`.

- Selecting triggers a `PUT`; sending does not.
- A selection is applied locally at once. If the `PUT` fails, a warning is displayed
  and the next message carries the selection with `chosen`.
- In an unsent chat the selection is a draft and travels with the message. After that
  the record is loaded and replaces it, even with a different value from another
  device. An absent record displays "Not saved". There is no automatic retry, as the
  client can't know if something newer exists.
- During loading only the icon is displayed and the picker is locked. Sending waits up
  to five seconds, then proceeds without a statement, and the picker offers a retry.
  "Send" stays offered meanwhile, as a disabled button would drop Enter silently: the
  press itself waits (`core/models/use-press-waits.ts`), counts once, sends what was
  written when it was made, and ends without sending if the chat is left.
  Regenerating and answering a question card carry no statement anyway and don't wait.
  The side chat has to wait in any case, since the server doesn't know its parent.
- Agents with a fixed model bypass the initial values entirely.
- Adjustments made by the page, for instance "Quick" on a model without thinking times,
  are displayed and sent but not recorded.
- Old values in the browser are imported once per person. Until that succeeds they
  serve as a fallback for absent records; later they are ignored. Existing records
  don't have to wait for the import.

The dialog is `components/workspace/chats/composer-options.tsx`, with the new parts in
`chat-options.tsx`:

- The button displays the effective model, plus the thinking time unless normal. Long
  names are truncated so that the row stays on one line.
- A line with a checkbox appears if this chat or the initial values deviate from the
  defaults, and it is checked if they match each other. Effective values are compared,
  so a disabled model equals the default. For agents with a fixed model the line
  mentions the agent and the checkbox is omitted.
- The sentence about recipients is loaded from `GET /api/where-text-goes` whenever the
  dialog opens (`core/models/where-text-goes.ts`). It doesn't depend on the selected
  model, because of fallbacks.

## Endpoints

Responses have `no-store` and contain only the caller's own data, for administrators
too. A browser session is required, except that a connected chat app may use the first
pair for its user. API keys are rejected.

| Endpoint | Purpose |
| --- | --- |
| `GET`, `PUT /api/threads/{id}/model-choice` | record of an accessible chat. `kept: false` means absent, `begins: true` that the first message is still ahead |
| `GET`, `PUT /api/model-choices/new-chats` | initial values |
| `POST /api/model-choices/from-browser` | import |

`PUT` requires both keys, nullable, so that an omission is an error and not a reset.
Model names are not validated against the lists.

The import body has `chats` (map of chat to model), `general` (the browser's global
values, with the default spelled out, which matters for agents with a fixed model) and
`new_chats` (the same without it):

- Each accessible chat lacking a record gets its entry from `chats` or else the global
  model, combined with the global thinking time. Synth conversations the person was
  added to are included even if they haven't written there.
- Global values are not applied to conversations from chat apps, where they had no
  effect previously.
- `new_chats` is stored unless initial values exist.
- Unknown, inaccessible and malformed chat ids are ignored.

The import is a single transaction. A failure leaves nothing behind, and repeating it,
also after a lost response, only fills what is absent. The same goes for a second
browser with different values. A chat joined afterwards starts with the initial values,
as it would have with the first browser.
