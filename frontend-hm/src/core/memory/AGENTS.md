# Memory queries

Both memory pages read one page of items at a time through `MemoryItemList`
(`item-list.ts`): one read is open at most, an answer for an older search or
asked before a change here is dropped and asked again, and the shown list stays
until the next one arrives. Rows, focus and merging use `itemKey` (agent and
id); an id can change after an edit. Changes ask for `?answer=item` and are
applied to the list, never by reading the whole memory. The settings row reads
only the number (`useMemoryCount`), which the list keeps current. When the
window gets the focus back, the first page is read again and later pages stay;
a change that finds its item gone (404) reads the list again. Regressions are in
`tests/unit/core/memory/`.

Personal Settings shows the fact sheet, which verifies a source using the
existing thread reader before offering its link. Keep the draft in the sheet on
failure. A synth's memory is read with the synth routes and stays separate.
