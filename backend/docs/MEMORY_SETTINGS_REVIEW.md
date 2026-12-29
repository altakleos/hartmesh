# Memory Settings Review

Use this when reviewing the Memory Settings add/edit flow locally with the fewest possible manual steps.

## Quick Review

1. Start DeerFlow locally using any working development setup you already use.

   Examples:

   ```bash
   make dev
   ```

   or

   ```bash
   make docker-start
   ```

   If you already have DeerFlow running locally, you can reuse that existing setup.

2. Open `Settings > Memory`.

   Default local URLs:
   - App: `http://localhost:2026`
   - Local frontend-only fallback: `http://localhost:3000`

3. Add a few sample facts from Settings or load the optional fixture into a disposable local store with the command below.

## Bulk Local Review

For a database-backed installation, start the upgraded Gateway once before
loading samples. It migrates existing facts. The sample loader does not.
`migrate_memory_markdown.py` and `load_memory_sample.py --target` refuse
file operations when personal memories are in the database.

To replace the main chat memory for every registered user in a disposable review environment:

```bash
cd backend
uv run python ../scripts/load_memory_sample.py --all-users
```

This command:

- supports SQLite and PostgreSQL registered-user databases;
- creates a unique timestamped backup directory under `.deer-flow/memory-sample-backups/` before replacing memory, even when imports start in the same second;
- imports through the configured memory storage provider; and
- rejects `database.backend: memory`, which has no persistent user registry.

Bulk loading replaces every registered user's main chat memory. Do not run it against an environment containing memory you need to preserve. Backups accumulate until removed manually. On POSIX, each new backup directory is private to the creating OS user (mode 0700); restoring as another user may require adjusting permissions. Pass `--no-backup` only when losing the existing memory is acceptable.

## Minimal Manual Test

1. Click **Add a fact** and enter `Reviewer-added memory fact`. Press **Add**.
2. Confirm the fact appears first with **Added by you** below it and takes focus.
3. Open the new row, press **Change**, edit the text, and press **Save**.
4. Refresh the page and confirm the changed fact is still present.
5. Open a disposable sample fact, press **Delete** and confirm. Then try **Forget everything** and check that Settings returns to the empty state.

When there are at least ten facts, try searching for part of a fact's text.

## Fixture Files

- Sample fixture: `backend/docs/memory-settings-sample.json`
- Default storage with SQLite or PostgreSQL: the application's `memory_items` table
- File-backed installations only: `backend/.deer-flow/users/{user_id}/memory.json` and the associated fact files
- Bulk backups: `backend/.deer-flow/memory-sample-backups/{timestamp}-{unique-suffix}/{user_id}.json`

On file-backed installations, for an explicit one-file copy, pass `--target PATH` to the loader. Its sidecar backup is `{target.name}.bak-{timestamp}-{unique-suffix}` beside the target; repeated imports never reuse a backup path. There is no implicit target because authenticated sessions use different per-user paths.
