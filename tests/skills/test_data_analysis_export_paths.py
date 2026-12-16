"""Exercise output paths with real DuckDB queries and filesystem exports."""

import csv
import json
import os
import runpy
import subprocess
import sys
from contextlib import chdir, nullcontext
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")
pytest.importorskip("openpyxl")
SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "skills/public/data-analysis/scripts/analyze.py"
)


def assert_export(path, extension, empty=False):
    if extension == "csv":
        with path.open(encoding="utf-8", newline="") as handle:
            assert list(csv.reader(handle)) == (
                [["answer", "label"]]
                if empty
                else [["answer", "label"], ["42", "分析"]]
            )
    elif extension == "json":
        assert json.loads(path.read_text(encoding="utf-8")) == (
            [] if empty else [{"answer": 42, "label": "分析"}]
        )
    else:
        assert path.read_text(encoding="utf-8") == (
            "| answer | label |\n| --- | --- |\n" + ("" if empty else "| 42 | 分析 |\n")
        )


@pytest.mark.parametrize("extension", ["csv", "json", "md"])
@pytest.mark.parametrize("path_kind", ["basename", "dot", "nested", "absolute"])
@pytest.mark.parametrize("empty", [False, True])
def test_query_exports_to_requested_path(tmp_path, extension, path_kind, empty):
    analysis = runpy.run_path(str(SCRIPT))
    name = f"report.{extension}"
    output = {
        "basename": name,
        "dot": f"./{name}",
        "nested": f"new directory/reports/{name}",
        "absolute": str(tmp_path / "absolute" / name),
    }[path_kind]
    sql = "SELECT 42 AS answer, '分析' AS label" + (" WHERE false" if empty else "")
    with chdir(tmp_path), duckdb.connect() as con:
        result = analysis["action_query"](con, sql, {}, output)
        assert result == f"Results exported to {output} ({0 if empty else 1} rows)"
        assert_export(Path(output), extension, empty)


def run_cached_export(tmp_path, sources, sql, output):
    # Build the real CSV cache without requiring the optional spatial extension.
    # The subprocess then exercises main's normal cache-hit and export branches.
    temp_dir = tmp_path / "runtime"
    cache_dir = temp_dir / ".data-analysis-cache"
    cache_dir.mkdir(parents=True)
    analysis = runpy.run_path(str(SCRIPT))
    scope = analysis["main"].__globals__
    scope["CACHE_DIR"] = str(cache_dir)

    def load_csv(con, files):
        table_map = {}
        for path in files:
            analysis["_load_csv"](con, path, table_map)
        return table_map

    scope["load_files"] = load_csv
    with analysis["open_analysis_cache"]([str(source) for source in sources]):
        pass
    return subprocess.run(
        [
            sys.executable,
            "-B",
            str(SCRIPT),
            "--files",
            *(str(source) for source in sources),
            "--action",
            "query",
            "--sql",
            sql,
            "--output-file",
            str(output),
        ],
        cwd=tmp_path,
        env={
            **os.environ,
            "TMPDIR": str(temp_dir),
            "TEMP": str(temp_dir),
            "TMP": str(temp_dir),
            # HartMesh caches in the chat workspace; point it at this cache.
            "DATA_ANALYSIS_CACHE_DIR": str(cache_dir),
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )


@pytest.mark.parametrize("extension", ["csv", "json", "md"])
def test_cli_exports_basename_from_real_read_only_cache(tmp_path, extension):
    source = tmp_path / "source.csv"
    source.write_text("answer,label\n42,分析\n", encoding="utf-8")
    output = f"report.{extension}"
    completed = run_cached_export(tmp_path, [source], "SELECT * FROM source", output)
    assert completed.returncode == 0, completed.stderr
    assert "Cache hit!" in completed.stderr
    assert f"Results exported to {output} (1 rows)" in completed.stdout
    assert_export(tmp_path / output, extension)


@pytest.mark.parametrize("parent_is_file", [False, True], ids=["missing", "file"])
def test_cli_query_failure_leaves_export_parent_untouched(
    input_sources, tmp_path, parent_is_file
):
    parent = tmp_path / "reports"
    if parent_is_file:
        parent.write_text("existing file\n", encoding="utf-8")
    output = parent / "result.csv"

    completed = run_cached_export(
        tmp_path, input_sources, "SELECT missing_column FROM first", output
    )

    assert "SQL Error:" in completed.stdout
    assert "Available tables:" in completed.stdout
    assert "Results exported" not in completed.stdout
    assert "Traceback" not in completed.stderr
    assert not output.exists()
    if parent_is_file:
        assert parent.read_text(encoding="utf-8") == "existing file\n"
    else:
        assert not parent.exists()


@pytest.fixture
def input_sources(tmp_path):
    sources = [tmp_path / "first.csv", tmp_path / "second.csv"]
    for source, value in zip(sources, [10, 20]):
        source.write_text(f"amount\n{value}\n", encoding="utf-8")
    return sources


@pytest.mark.parametrize(
    "path_kind",
    ["absolute", "relative", "parent", "second", "hardlink", "symlink"],
)
def test_cli_rejects_export_over_an_input(input_sources, tmp_path, path_kind):
    sources = input_sources
    original = [source.read_bytes() for source in sources]
    output = sources[0]
    if path_kind == "relative":
        output = Path("first.csv")
    elif path_kind == "parent":
        (tmp_path / "nested").mkdir()
        output = Path("nested/../first.csv")
    elif path_kind == "second":
        output = sources[1]
    elif path_kind in {"hardlink", "symlink"}:
        output = tmp_path / "alias.json"
        try:
            if path_kind == "hardlink":
                output.hardlink_to(sources[0])
            else:
                output.symlink_to(sources[0])
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"{path_kind} unavailable: {exc}")

    completed = run_cached_export(
        tmp_path, sources, "SELECT amount * 2 AS doubled FROM first", output
    )

    assert [source.read_bytes() for source in sources] == original
    assert completed.returncode == 2
    input_file = sources[1] if path_kind == "second" else sources[0]
    assert (
        f"--output-file {output} refers to input file {input_file}" in completed.stderr
    )
    assert "Traceback" not in completed.stderr
    assert "Results exported" not in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="Windows resolves missing/.. eagerly")
def test_cli_rejects_input_after_creating_output_parent(input_sources, tmp_path):
    sources = input_sources
    original = [source.read_bytes() for source in sources]
    output = tmp_path / "missing" / ".." / sources[0].name
    assert not output.exists()

    completed = run_cached_export(
        tmp_path, sources, "SELECT amount * 2 AS doubled FROM first", output
    )

    assert [source.read_bytes() for source in sources] == original
    assert completed.returncode == 2
    assert (
        f"--output-file {output} refers to input file {sources[0]}" in completed.stderr
    )
    assert "Results exported" not in completed.stdout


def test_cli_rechecks_export_target_after_directory_preparation(
    input_sources, tmp_path, monkeypatch
):
    source = input_sources[0]
    output = tmp_path / "report.csv"
    original = source.read_bytes()
    analysis = runpy.run_path(str(SCRIPT))
    scope = analysis["main"].__globals__
    makedirs = os.makedirs

    def prepare_parent(path, mode=0o777, exist_ok=False):
        makedirs(path, mode=mode, exist_ok=exist_ok)
        if Path(path) == output.parent:
            output.hardlink_to(source)

    monkeypatch.setattr(os, "makedirs", prepare_parent)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(SCRIPT),
            "--files",
            str(source),
            "--action",
            "query",
            "--sql",
            "SELECT 1",
            "--output-file",
            str(output),
        ],
    )
    with duckdb.connect() as con, pytest.raises(SystemExit) as exc:
        scope["open_analysis_cache"] = lambda files: nullcontext((con, {}))
        analysis["main"]()
    assert exc.value.code == 2
    assert output.samefile(source)
    assert source.read_bytes() == original


def test_cli_still_overwrites_a_separate_result(input_sources, tmp_path):
    sources = input_sources
    original = [source.read_bytes() for source in sources]
    output = tmp_path / "result.csv"
    output.write_text("previous result\n", encoding="utf-8")

    completed = run_cached_export(
        tmp_path, sources, "SELECT amount * 2 AS doubled FROM first", output
    )

    assert completed.returncode == 0, completed.stderr
    assert "Cache hit!" in completed.stderr
    with output.open(encoding="utf-8", newline="") as handle:
        assert list(csv.reader(handle)) == [["doubled"], ["20"]]
    assert [source.read_bytes() for source in sources] == original


def test_export_rechecks_input_after_serialization(tmp_path):
    analysis = runpy.run_path(str(SCRIPT))
    source = tmp_path / "source.csv"
    source.write_bytes(b"amount\n42\n")
    output = tmp_path / "result.json"

    class DelayedValue:
        def isoformat(self):
            output.hardlink_to(source)
            return "2026-01-01"

    with pytest.raises(analysis["ExportOverInputError"]):
        analysis["_export_results"](
            ["when"],
            [(DelayedValue(),)],
            str(output),
            inputs={str(source): source.stat()},
        )
    assert source.read_bytes() == b"amount\n42\n"


@pytest.mark.parametrize("extension", ["md", "csv"])
def test_export_preserves_previous_result_on_format_failure(tmp_path, extension):
    analysis = runpy.run_path(str(SCRIPT))
    output = tmp_path / f"result.{extension}"
    output.write_bytes(b"previous report")

    class Unprintable:
        def __str__(self):
            raise ValueError("format failed")

    with pytest.raises(ValueError, match="format failed"):
        analysis["_export_results"](["amount"], [(Unprintable(),)], str(output))
    assert output.read_bytes() == b"previous report"
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("move_source", [False, True])
def test_export_checks_the_open_file_before_truncating(
    tmp_path, monkeypatch, move_source
):
    analysis = runpy.run_path(str(SCRIPT))
    source = tmp_path / "input.csv"
    source.write_bytes(b"amount\n42\n")
    original = tmp_path / "original.csv"
    output = tmp_path / "report.csv"
    real_open = os.open

    def retarget_on_open(path, flags, *args, **kwargs):
        if Path(path) == output:
            if move_source:
                source.rename(original)
                source.write_bytes(b"new input")
            output.hardlink_to(original if move_source else source)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", retarget_on_open)
    with pytest.raises(analysis["ExportOverInputError"]):
        analysis["_export_results"](
            ["total"], [(84,)], str(output), inputs={str(source): source.stat()}
        )
    assert output.read_bytes() == b"amount\n42\n"
    assert source.read_bytes() == (b"new input" if move_source else b"amount\n42\n")


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode and link semantics")
def test_export_follows_separate_result_link_and_preserves_mode(tmp_path):
    analysis = runpy.run_path(str(SCRIPT))
    report = tmp_path / "report.csv"
    report.write_bytes(b"previous report with longer contents")
    report.chmod(0o640)
    link = tmp_path / "latest.csv"
    link.symlink_to(report)
    analysis["_export_results"](["value"], [(42,)], str(link))
    assert link.is_symlink()
    assert report.read_bytes() == b"value\r\n42\r\n"
    assert report.stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(os.name != "posix", reason="POSIX creation permissions")
@pytest.mark.parametrize("mask", [0o022, 0o027, 0o077])
def test_new_export_uses_workspace_creation_permissions(tmp_path, mask):
    # Compare to an ordinary workspace file under the same umask and default ACL.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, runpy, sys
from pathlib import Path
analysis = runpy.run_path(sys.argv[1])
os.umask(int(sys.argv[2]))
Path("reference").touch()
analysis["_export_results"](["amount"], [(42,)], "report.csv")
""",
            str(SCRIPT),
            str(mask),
        ],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )
    assert (tmp_path / "report.csv").stat().st_mode == (
        tmp_path / "reference"
    ).stat().st_mode


def test_export_respects_write_denial_on_existing_report(tmp_path):
    analysis = runpy.run_path(str(SCRIPT))
    report = tmp_path / "private.csv"
    report.write_bytes(b"previous report")
    report.chmod(0o400)
    try:
        if os.access(report, os.W_OK):
            pytest.skip("the current user can write to read-only files")
        with pytest.raises(PermissionError):
            analysis["_export_results"](["amount"], [(42,)], str(report))
        assert report.read_bytes() == b"previous report"
    finally:
        report.chmod(0o600)


def test_invalid_input_parent_keeps_short_cli_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("ordinary file", encoding="utf-8")
    source = blocker / "source.csv"
    output = tmp_path / "result.csv"
    command = [
        sys.executable,
        "-B",
        str(SCRIPT),
        "--files",
        str(source),
        "--action",
        "query",
        "--sql",
        "SELECT 1",
        "--output-file",
        str(output),
    ]
    result = subprocess.run(
        command,
        env={**os.environ, "DATA_ANALYSIS_CACHE_DIR": str(tmp_path / "cache")},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert f"File not found: {source}" in result.stderr
    assert "Traceback" not in result.stderr
    assert not output.exists()


def test_disappearing_report_can_be_created_again(tmp_path, monkeypatch):
    analysis = runpy.run_path(str(SCRIPT))
    output = tmp_path / "report.csv"
    output.write_bytes(b"old report")
    source = tmp_path / "source.csv"
    source.write_bytes(b"amount\n21\n")
    original_stat = os.stat
    removed = False

    def read_then_remove(path, *args, **kwargs):
        nonlocal removed
        result = original_stat(path, *args, **kwargs)
        if not removed and str(path) == str(output):
            removed = True
            output.unlink()
        return result

    monkeypatch.setattr(os, "stat", read_then_remove)
    analysis["_export_results"](
        ["total"], [(42,)], str(output), inputs={str(source): source.stat()}
    )
    assert removed
    assert output.read_bytes() == b"total\r\n42\r\n"
    assert source.read_bytes() == b"amount\n21\n"


@pytest.mark.parametrize("extension", ["csv", "json", "md"])
@pytest.mark.parametrize("writable_parent", [True, False], ids=["outputs", "cache"])
def test_large_export_spills_to_writable_workspace_storage(
    tmp_path, monkeypatch, extension, writable_parent
):
    analysis = runpy.run_path(str(SCRIPT))
    scope = analysis["_export_results"].__globals__
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    report = outputs / f"report.{extension}"
    report.write_bytes(b"old report")
    if not writable_parent:
        outputs.chmod(0o555)
    cache = workspace / ".cache" / "data-analysis"
    cache.mkdir(parents=True)
    monkeypatch.setitem(scope, "CACHE_DIR", str(cache))
    # Make the test deterministic even under a privileged CI account.
    access = os.access

    def can_use(path, mode, **kwargs):
        if not writable_parent and Path(path) == outputs and mode & os.W_OK:
            return False
        return access(path, mode, **kwargs)

    monkeypatch.setattr(os, "access", can_use)
    temporary_file = scope["tempfile"].TemporaryFile
    spills = []

    def open_spill(*args, **kwargs):
        spills.append(kwargs.get("dir"))
        return temporary_file(*args, **kwargs)

    monkeypatch.setattr(scope["tempfile"], "TemporaryFile", open_spill)
    text = "x" * (1024 * 1024 + 1)
    try:
        analysis["_export_results"](["content"], [(text,)], str(report))
        assert spills == [str(outputs if writable_parent else cache)]
        assert text in report.read_text(encoding="utf-8")
        assert list(outputs.iterdir()) == [report]
        assert not list(cache.iterdir())
    finally:
        outputs.chmod(0o755)
