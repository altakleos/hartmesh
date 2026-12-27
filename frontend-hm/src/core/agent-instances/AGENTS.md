### Synths

`core/agent-instances/synths.ts` holds the views and requests. Only `isOwner` decides what a
reader may change; only `sharing`, fixed at creation, decides between the private and the
shared form of a text, never `shared_count`; `owner_id === null` is a synth without an owner.
`useRefusalReader` and `refusals.ts` turn a refusal code into the sentence for that reader;
server prose is never shown. A code the table does not hold reads as the general error.
Mark notices as seen with the `loaded_at` of the list the page first showed, once per visit.
Only Settings' Memory section reads memory, and only for the owner.
Synth Settings addresses restore the opening row and scroll on Back.
What is typed for a new synth or a shared copy stays in this tab (`kept-synth.ts`), since the
browser's Back and Forward ask nothing. A confirmed creation, "Leave" in the question, or
signing out drops it. A press whose answer was lost is sent again under its remembered id
(`unfinished.ts`).

The conversation routes answer who may read: a 404 from `GET …/participants` withdraws the
conversation. Senders come from the Gateway's stamp (`senderOf`), so nobody edits or repeats
another person's message. Branching, adding people and leaving follow the conversation's kind.
A line about an added person is placed by time and is no message.

A synth's details are one of the reads that lock the message box. A read lost on the way is
tried again (`core/api/lost-read.ts`; a 502, 503 or 504 counts as lost), and a lost refresh
keeps what was last answered. Any other answer is not repeated, and a refusal replaces the
details.

Publish unfinished pages together and retain expanded Done rows on refresh.
Work routes select list, detail, form or history. All readers may delegate, start
or resume. Only owners edit, answer and review exact statements. Owner or requester
can stop. Keep file references, strip projection metadata, pick library files by
name and confirm unavailable replacements. Work and Attention use their own area
routes for exact paths. Link only readable chats (`conversation_readable`).
Retire actions on account or permission changes. Preserve draft and review
revisions across polls. Retry uncertain operations with identical IDs and bodies.
Brief policy changes require adoption. Date confirmations only from `brief_changed_at`.

Queue answer uploads through the library and await confirmed paths. Never persist
chips or delete files on removal. Keep forms editable on read errors. On question
replacement, warn, reset choice and await the new question before saving. Preserve
questions and replies during holds. Store only draft text and question ID per tab,
account and assignment. Decisions and acceptance cite all response IDs. Start only
on explicit combined actions after save confirmation. Activation checks access
and run/agent limits without naming a chat. Recovery keeps chat binding. Never
replace unresolved attempts. Bind Stop and retries to the same attempt and
revisions. Distinguish candidate and submitted reports. Advanced recovery of
stopping or uncertain attempts requires the owner and exact completed containment
receipts.

`area-files.tsx` shows one conversation's, one assignment's or the earlier files;
`library-files.tsx` the library. Each shows only the unfinished changes of its own place.
`storage-busy` replaces the list, for the owner too. A save to the library of a shared synth
asks first; repeat an unanswered one with its operation.

### Assignment proposals

Synth chats only: validate assignment proposal version, tool identity and
bounded draft fields. Keep the result in steps and end with an
`assistant:assignment-card` group. Web opens the form with the draft.
Telegram shows plain text and an Assignments link without mutation or
draft state. See the [Work guide](../../../../backend/docs/TELEGRAM_WORK.md).
