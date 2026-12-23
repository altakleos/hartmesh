# Data-analysis source and SQL correctness

`analyze.py` allocates lookup aliases and SQL table names together. Neither may
shadow an existing alias or SQL name (case-insensitively). Both CSV files and Excel
sheets use this allocator; reserve a name only after CREATE TABLE succeeds.

Cache identity includes input order, filesystem-encoded basenames, per-file content
digests, and a namespace version. Directory relocation alone does not change a
readable input's identity. Bump the namespace if table-mapping semantics change.

Cache publication uses `open_analysis_cache()`: build in a private UUID directory
under the chat's `.cache/data-analysis/generations-v1/` (an AI agent's run: under
its current directory inside `/mnt/spaces/home`; or `DATA_ANALYSIS_CACHE_DIR`), close the DuckDB writer, reopen
read-only, then atomically replace one manifest containing its generation and map.
Never publish metadata while an import writer still owns the database. Validate
the manifest, allocator invariants and physical main-schema tables before reuse;
invalid entries rebuild. Flat legacy caches are ignored, not migrated or deleted.
Remove private builds if manifest preparation fails or an unsuccessful
replacement leaves its unique temporary source in place. Retain a generation
when publication may have happened because another process may be reading it.
Concurrent cold builders can repeat work but never share a writable database.
On POSIX, all readers/builders hold a shared lifetime flock on the stable cache
root `.retention.lock`. After closing the connection, try exclusive nonblocking
cleanup: keep the newest three completed manifests and remove unreferenced
completed generations. Never unlink/recreate that lock, delete an incomplete
private build, or prune while any analysis holds a shared pin. Retention converges
when analyses close; other platforms retain generations for manual cleanup.
Stop analyses before manual cleanup. No power-loss durability guarantee.
Keep real-DuckDB process-barrier and failure-cleanup regressions in
tests/skills/test_data_analysis_cache_lifecycle.py. Use production CSV loading
without runtime extension downloads. The reader at the publication barrier must
reuse the published generation without loading the source again.

Regressions live under the repository's root tests directory. They use
real DuckDB. Excel and CLI integration additionally run with an already installed
official spatial extension via `DEERFLOW_TEST_SPATIAL_DIRECTORY`; default tests
never download that extension. Keep table lookup and persisted-cache checks tied
to distinct source values, rather than only inspecting generated names.

Bind file paths and Excel sheet names as SQL values. Quote generated table and
column identifiers by doubling embedded double quotes. Never rewrite user SQL
with regular expressions: unique original names resolve through temporary views
over canonical tables in the main schema, including on read-only cache hits.
Keep these views connection-local and preserve normal CTE shadowing.

The sandbox image provides DuckDB, pandas, openpyxl and xlrd. Workbook loading
uses pandas with the content-appropriate reader, including XLS/XLSM. Preserve
literal NA/NULL strings, text identifiers and nulls; normalize incompatible mixed
columns to text and infer compatible columns from every row. Restore DuckDB
sampling after failures and invalidate the Excel cache key when semantics change. Never launch
installers or download DuckDB extensions. After DuckDB rejects a readable CSV, check UTF-8 incrementally and explain how to
convert invalid input. Keep DuckDB's diagnostic for valid UTF-8 and I/O errors.
CSV analysis does not require the Excel
reader to import successfully. Preserve unavailable-cache in-memory operation.

Export paths resolve relative to the caller's working directory, including bare
filenames. Keep real DuckDB regressions for CSV/JSON/Markdown, empty results,
existing and missing parent directories, and the cache-hit CLI path in
`tests/skills/test_data_analysis_export_paths.py`.

Check every input before loading and after preparing output directories.
Format before opening the destination. Open without truncation, compare the
opened file to the original and current input identities, then truncate and
write through that same descriptor. Preserve existing permissions and link
targets for separate reports. New files use ordinary workspace creation
permissions, including the process umask and directory default ACL.
Spill reports over 1 MiB to the writable report directory or workspace
storage before considering the system temp directory. Sandbox temporary
storage can consume the memory needed to finish a large export.

Markdown exports use the same cell escaping for headers and values. Encode
inline markup as text, escape backslashes before pipes and normalize CRLF, CR, and LF to inline `<br>` breaks;
raw newlines must not split one query-result row across Markdown table rows.

JSON exports require unique result column names under case-sensitive JSON key
semantics. Reject duplicate names before opening the output file and direct the
caller to explicit SQL aliases; never silently overwrite one column with another.
CSV and Markdown exports continue to preserve duplicate column headers.
List each duplicate name once in result-column order, using `repr` so embedded
line breaks remain escaped. At the CLI action-dispatch boundary, report
`ValueError` as a short stderr error with a nonzero exit; close the connection
in `finally` for both successful and failed actions. Other exceptions propagate.

Format JSON through the checked spool. DECIMAL values are numbers only if the
shortest float text equals the original value, or if a double holds the integer
exactly and it can be written as an integer. Apply date, time, binary and
decimal conversion inside lists, structs and maps. Check both duplicate JSON
key text and DuckDB result types that can lose MAP keys during Python conversion.
Use type information to recognize composite MAP keys returned in parallel
key and value lists. Date and timestamp bounds used as keys are ambiguous
with infinity in Python. Refuse those keys while retaining ordinary dates,
timestamps and other values. See `tests/skills/test_data_analysis_json_export.py`.

Integral Excel columns fitting signed 64-bit retain nullable BIGINT; do not
coerce fractional, mixed or out-of-range columns to that width. Real workbook
regressions cover signed large values, unsigned overflow, nulls, literal
identifiers and cached readback. Changes to materialized types invalidate the
Excel input cache namespace while retaining immutable existing generations.
