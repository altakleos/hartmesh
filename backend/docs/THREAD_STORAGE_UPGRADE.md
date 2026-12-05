# Upgrade ordinary conversation storage from HartMesh .96

The logical thread ID stays case-sensitive. Existing chat URLs, artifact links,
database rows and checkpoint IDs keep their spelling. Lowercase physical names
stay in place. A mixed-case ID uses a new physical name on ordinary storage.

The Gateway and embedded client check ordinary storage before starting. A
fresh installation qualifies automatically. An existing raw mixed-case directory
or an unqualified case-insensitive directory containing lowercase names requires
an offline inventory. On a case-insensitive disk, the spelling shown by a
directory listing alone cannot identify every thread that historically used it.

## Prepare the volumes

1. Stop all Gateways, embedded clients, scheduled workers and provisioners using
   the storage. Drain active runs and storage leases. Stop and remove the old
   sandbox containers and Pods, including warm or idle ones whose mounts still
   refer to the old layout. For Redis-backed sandbox ownership, verify that
   owners have released their leases or wait for expiry. Keep writers stopped
   through verification.
2. Take a consistent backup of the database, checkpoints, config and complete
   data volumes, including fallback thread files, separate JSONL storage and
   each provisioner hostPath. Verify the backup on an isolated restore by
   opening a known conversation and downloading an existing attachment with
   the .96 version. Keep a record of its ID, URL and file checksum.
3. Use the Gateway's original working directory, environment and config. Check
   the actual mounted filesystem and source for each volume. With
   `run_events.backend: jsonl`, event history lives under
   `<Gateway working directory>/.deer-flow/threads`, which can differ from
   `DEER_FLOW_HOME/threads`. Normal storage checks cover both, plus
   `DEER_FLOW_HOME/users/<owner>/threads`. Managed Space conversation and
   volume roots retain their own layout and lifecycle.

## Review and apply

Set `repo` to the absolute checkout path. Run these commands in the Gateway's
working directory. The first command reads the selected storage and prints the
planned renames.

```sh
uv run --no-sync --project "$repo/backend" python "$repo/backend/scripts/migrate_thread_storage.py"
uv run --no-sync --project "$repo/backend" python "$repo/backend/scripts/migrate_thread_storage.py" --apply --offline
```

The tool preflights all selected buckets before the first move. It checks exact
historical ownership, existing destinations, nested mounts and sandbox creation
locks. For a layout that needs ownership records it opens the configured database
read-only and checks for unexpired run leases. Run records supply additional
historical ID spellings. A run requester does not establish file ownership. It renames each ordinary thread
directory as a unit on the same filesystem. That retains uploads, outputs,
workspaces, metadata and JSONL run history. A clean, lowercase-only layout on
a case-sensitive filesystem needs zero renames.

For an install that used an in-memory database, or a database with incomplete
thread metadata, prepare an inventory from trusted records such as checkpoint
history, exports or a verified pre-upgrade backup. Include **every** historical
spelling and owner for each affected case-insensitive name. A directory listing
alone is insufficient. Pass `--inventory /path/to/inventory.json` to both
commands. Each entry identifies the original logical ID and its owner.

```json
[{"thread_id":"ReleaseReview","user_id":"alice"}]
```

A null owner can identify an unscoped fallback thread. A per-user directory
requires a matching recorded owner. The tool rejects duplicate inventory IDs
and conflicting database owners. A configured durable database with inaccessible
records must be made available read-only. If a case-insensitive leaf has two
possible owners or IDs, preserve it offline and recover each conversation's
verified files from a source that distinguishes them. Never assign the entire
leaf to the spelling that appears in the directory listing.

For a separately located provisioner hostPath, run the tool where the **actual
node bucket** is visible, using the same configured database or a verified
inventory with the original in-memory configuration. Pass
`--threads-bucket /mounted/ordinary-thread-bucket`. This selects only the
explicitly named provisioner buckets and can be repeated. Review all node
buckets before applying each node's plan. Run once more with the same selection
and `--apply --offline` to qualify them. Confirm the hostPath identity on
every eligible node with the platform operator. A matching pathname inside a
Gateway container cannot identify an independently mounted kubelet directory.
Never supply a managed volume, a conversations directory or an unmounted
placeholder. When the fallback threads directory also backs provisioner Pods,
qualify it explicitly with `--threads-bucket` as well as checking the ordinary
Gateway layout.

An embedded application that supplies a custom thread-data or JSONL base
directory must also qualify its actual base. For a custom thread-data base,
use that path as `DEER_FLOW_HOME` with the application's database configuration.
For a custom JSONL base use `--jsonl-bucket /custom/base/threads` in the plan
and apply commands. This qualifies only that bucket. Preserve the Gateway's
original working directory and root when qualifying its separate storage.

The older `migrate_user_isolation.py` command imports data from before per-user
storage. A .96 installation already using per-user storage needs only the
case-sensitive cutover. If both steps apply, complete this cutover first, then
run the older importer with `--dry-run`. Its JSONL-only directories stay in
fallback storage. When a fallback directory contains both `runs/` and thread
files, it stops before moving any directories. With all writers offline,
verify the logical owner and the destination is empty, preserve `runs/` in its
original location, and relocate the verified sibling thread files to
`users/<owner>/threads/<same physical name>/`. Compare backup checksums and
rerun the older importer's dry run. A qualified provisioner hostPath belongs to
its Pods and stays in place. The older CLI also preserves fallback storage when
a provisioner URL is configured and its PVC topology is unknown. For a PVC
deployment supply the actual provisioner's `USERDATA_PVC_NAME` environment
from the deployment manifest when running that older command.

## Verify, resume, or roll back

Re-run the read-only plan on each selected layout and expect zero moves. Start
the upgraded Gateway and provisioner with their corresponding images. Open the
recorded chat URL under the same account, check its history, and compare the old
artifact link's content with the saved checksum. Check that a fresh sandbox for
that conversation sees its workspace and outputs.

After an interruption, keep writers stopped and repeat the same plan and apply
commands. Completed directory renames retain their canonical names. If both
the source and destination exist, preserve both and reconcile them from the
backup. Keep qualification markers with their original qualified data. When
restoring .96 data, restore the **complete pre-cutover volume**, including its
original markers, or use a fresh empty restore destination. Overlaying pre-cutover
files onto an already qualified volume can leave a stale qualification marker.

To roll back, stop the upgraded writers and new containers, save any changes
made since cutover, and restore the pre-cutover database, checkpoints and data
volumes together under the .96 binaries. Repeat the history and attachment
checksum checks using the saved link before reopening traffic.
