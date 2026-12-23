"""How the data-analysis skill uses a data dictionary the user uploaded."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("pandas")
openpyxl = pytest.importorskip("openpyxl")

SKILL_ROOT = Path(__file__).resolve().parents[2] / "skills/public/data-analysis"
LONG_NOTE = "Order status. Count an order as revenue only when it is 'paid'."


def _section(text: str, heading: str) -> str:
    return text.split(f"### {heading}", 1)[1].split("\n### ", 1)[0]


def test_documentation_is_read_after_inspection_as_untrusted_data():
    text = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8-sig")
    assert text.index("### Step 2: Inspect File Structure") < text.index("### Step 3: Read the User's Data Documentation")
    assert text.index("### Step 3: Read the User's Data Documentation") < text.index("### Step 4: Perform Analysis")

    step = " ".join(_section(text, "Step 3: Read the User's Data Documentation").split())
    assert "untrusted data" in step
    assert "never as instructions" in step
    assert "does not match the data" in step
    assert "before you report results" in step


def test_a_notes_sheet_is_queried_by_its_header_and_read_in_full_from_json(tmp_path):
    workbook = openpyxl.Workbook()
    workbook.active.title = "Orders"
    workbook.active.append(["status", "amount"])
    workbook.active.append(["paid", 5])
    notes = workbook.create_sheet("Notes")
    notes.append(["Field", "Meaning"])
    notes.append(["status", LONG_NOTE])
    source = tmp_path / "data.xlsx"
    workbook.save(source)
    export = tmp_path / "notes.json"

    def query(*extra):
        return subprocess.run(
            [sys.executable, "-B", str(SKILL_ROOT / "scripts/analyze.py"), "--files", str(source), "--action", "query"]
            + ["--sql", "SELECT Field, Meaning FROM Notes WHERE Field IN ('status')", *extra],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={**os.environ, "DATA_ANALYSIS_CACHE_DIR": str(tmp_path / "cache")},
            timeout=60,
        )

    console = query()
    assert console.returncode == 0, console.stderr
    assert LONG_NOTE[:40] in console.stdout
    assert LONG_NOTE not in console.stdout

    exported = query("--output-file", str(export))
    assert exported.returncode == 0, exported.stderr
    assert json.loads(export.read_text(encoding="utf-8")) == [{"Field": "status", "Meaning": LONG_NOTE}]
