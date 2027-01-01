# File evidence

The Gateway can associate a small file with earlier tool results. It checks the
admitted volume, path, revision and bytes during delivery. A later check before
an edit cannot establish what was read. For a verified copy the evidence follows
the destination version. The index never authorizes access or changes a send.

The Gateway checks files up to 1 MiB. Each volume keeps up to 64 records within
64 KiB in its private control directory. Folder moves inspect up to 256 entries.
The private and checkpoint indexes reserve 1 KiB per oversized record for its
key, revision and digest. They trim fingerprints first, then reads if necessary.
Each trimmed set leaves its own gap. Older records may still be evicted.
The index contains hashed keys, file revisions, digests and internal references.
Keep the control directory private. Never mount it in an agent container or
include it in file exports. Shared bytes need no changes.

An interrupted write can leave a private temporary index. The next publication
under the volume lock replaces it. Missing or evicted records, mismatched
revisions and unsupported storage leave the origin uncertain. Earlier records
can remain until eviction. Releasing the volume retires and purges both the
data and control roots. A saved result restored from a blob uses its own
message receipt in the chat checkpoint. Removing that checkpoint removes the
receipt with it.

No file conversion is required. Each new record carries the producer's
instruction fingerprints alongside those of the saved content. A legacy
entry may identify the content alone.
Without both copies of the coverage marker the reader keeps known references
and records an instruction gap, including on further copies and saves. The
previous reader keeps known fingerprints but collapses identical entries
when appending. After an upgrade an older helper's append therefore leaves
a gap even if it preserved an earlier marker and reported no uncertainty.
The Gateway checks the current revision again. Restore storage
and its private control directory together. A restore with changed file identity
cannot recover the earlier assurance.
