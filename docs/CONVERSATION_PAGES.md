# Reading a synth's conversations

On SQL installations, POST a JSON object to
`/api/agent-instances/{instance_id}/conversations/page`. Optional fields
are `limit` and `cursor`. Pass the returned cursor back until it is null.
A 409 asks you to start again. Refresh to see new conversations or a new
order. Names, previews and access are checked again as you page.

Rows distinguish `work_unread` from `colleague_unread`. Null means unknown.
GET the latest page at `/api/threads/{thread_id}/messages/view` and send its
opaque `position` in a JSON object to POST
`/api/threads/{thread_id}/messages/acknowledge` after showing it.
A later update stays unread. An old client continues to track only work.

## Operation

Gateway reads the complete bundled `deerflow/config/discovery_limits.json`
on each list call. All fields are positive integers. Missing, repeated,
out-of-range or extra fields make paging unavailable. Defaults ship with
the package. Replace the file as a unit when changing limits.

| Setting | Default | Maximum | Meaning |
| --- | ---: | ---: | --- |
| page | 20 | 100 | Default rows |
| preview | 160 | 1024 | Characters shown |
| seconds | 900 | 3600 | Lifetime of an order |
| orders | 8 | 32 | Orders per account |
| positions | 100000 | 250000 | Rows per order |
| batch | 64 | 512 | Cleanup and search batch |
| group_page | 4 | 16 | Default results per search group |

Starting a list purges expired orders in batches and evicts older orders
for that reader. Oversized lists return 503. An order keeps references
without message text. Account removal clears the reader's orders.
Deleting a thread removes its references.

Migrations 0108 and 0109 add message and participation markers and temporary
list tables. Earlier messages start without a new marker. Back up before
upgrading. Downgrading discards new markers and orders. Existing work read
positions remain in their original tables.

## Grouped search

POST `/api/search/groups` with `query`, `locale` (en-US or zh-CN) and an IANA
`time_zone`. A blank query yields a single `recent` group. Otherwise look
for `chats`, `tasks`, `files` and `people`. File search uses names. The
people group includes synths and applies the directory disclosure limit.

Each group returns `items`, `coverage`, `total`, `more` and `cursor`.
An empty batch can still have more work. Repeat the query with `group`
and its cursor. Totals can be null when the scan is incomplete. The
server may rescan earlier candidates to rank a later page. Smaller
batches reduce work per request and can increase total database work.
Start again on HTTP 409. Cursors expire using the same seconds setting
as conversation lists. The original search endpoint remains available.

Deploy the limits file with the matching Gateway version. Migration 0110
records task creation links and instruction edit times. A downgrade loses
these additional details. Older conversations without a creation link
remain independent search results.
