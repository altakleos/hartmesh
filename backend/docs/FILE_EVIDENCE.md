# File evidence

The Gateway can associate a small file with earlier tool results. It checks the
admitted volume, path, revision and bytes during delivery. A later check before
an edit cannot establish what was read. For a verified copy the evidence follows
the destination version. The index never authorizes access or changes a send.

The Gateway checks files up to 1 MiB. Each volume keeps up to 64 records within
64 KiB in its private control directory. Folder moves inspect up to 256 entries.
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

No file conversion is required. Earlier software ignores the index. On return
to this version the Gateway checks the current revision again. Restore storage
and its private control directory together. A restore with changed file identity
cannot recover the earlier assurance.
