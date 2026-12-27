"""The browser parts are cut by measured time, and every test stays in one of them."""

import base64
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("browser_shard_weights", ROOT / "scripts/browser_shard_weights.py")
weights = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weights)


def test_parts_are_consecutive_cuts_of_even_time():
    assert weights.counts_for([10, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1], 2) == [1, 10]
    assert weights.counts_for([1, 1, 1], 5) == [1, 1, 1, 0, 0]


def test_a_skipped_test_takes_no_time_rather_than_the_average(tmp_path):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        tests = [{"path": [], "title": "runs", "outcome": "expected", "results": [{"duration": 2000}]}, {"path": [], "title": "waits", "outcome": "skipped", "results": []}]
        bundle.writestr("a.json", json.dumps({"fileName": "a.spec.ts", "tests": tests}))
    (tmp_path / "index.html").write_text("data:application/zip;base64," + base64.b64encode(archive.getvalue()).decode())
    assert weights.report_durations(tmp_path) == {("a.spec.ts", "runs"): 2.0, ("a.spec.ts", "waits"): 0.0}


def test_the_listing_is_read_in_the_order_playwright_runs_it():
    listing = "Listing tests:\n  [webkit-phone] › b.spec.ts:9:1 › en › holds @phone\n  [webkit-phone] › a/c.spec.ts:2:3 › holds\nTotal: 2 tests in 2 files\n"
    assert weights.listed_tests(listing) == [("b.spec.ts", "en › holds @phone"), ("a/c.spec.ts", "holds")]


def test_a_weighted_project_gives_every_part_the_same_weights_and_hands_them_to_playwright():
    job = yaml.safe_load((ROOT / ".github/workflows/e2e-tests.yml").read_text(encoding="utf-8"))["jobs"]["browser-project"]
    entries = job["strategy"]["matrix"]["include"]
    weighted = {entry["project"] for entry in entries if "weights" in entry}
    assert weighted == {"webkit-phone"}
    for project in weighted:
        parts = [entry for entry in entries if entry["project"] == project]
        # Parts with different weights would skip some tests and run others twice.
        (shared,) = {entry.get("weights") for entry in parts}
        counts = [int(count) for count in shared.split(":")]
        assert len(counts) == len(parts) and all(count > 0 for count in counts)
    step = next(step for step in job["steps"] if step.get("name") == "Run ${{ matrix.name }}")
    assert step["env"]["PWTEST_SHARD_WEIGHTS"] == "${{ matrix.weights }}"
