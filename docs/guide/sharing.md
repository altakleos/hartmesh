# Share a conversation with your company

Open the conversation’s **Share** action and review the preview. Sharing publishes
a snapshot of the visible messages and the selected presented files in **Company
shared**. Later changes to the conversation leave the published copy intact.

People who can read Company shared can open the snapshot and its included files.
File links open the selected publication member through the signed-in viewer’s
account. The source conversation keeps its own access rules.

Choose **Continue** to start a private conversation from the published messages.
The new conversation records where those messages came from. Personal memory
skips the copied turns and summaries that may repeat someone else’s words,
including after compaction. The person’s subsequent messages remain eligible
under their usual memory settings.

The Gateway serves snapshots at `/api/shared-conversations/{publication_id}`,
files at `/api/shared-conversations/{publication_id}/members/{member_id}`,
and continuations at `/api/shared-conversations/{publication_id}/continue`.
