#!/usr/bin/env python3
"""Work out PWTEST_SHARD_WEIGHTS so that the parts of a browser project take about as long as each other.

Playwright cuts its ordered list of tests into consecutive parts and counts
tests, not time. The weights say how many tests each part gets.

    cd frontend-hm
    pnpm exec playwright test --project=webkit-phone --list > list.txt
    gh run download <run> --pattern 'playwright-report-webkit-phone-*' --dir reports/<run>   # a few runs
    python3 ../scripts/browser_shard_weights.py list.txt --parts 5 reports/*

Put the result in that project's ``weights`` in .github/workflows/e2e-tests.yml.
Tests added later move the cuts a little; no test is ever left out.
"""

import argparse
import base64
import io
import json
import re
import statistics
import zipfile
from pathlib import Path

LISTED = re.compile(r"^\s*\[[^\]]+\] › (?P<file>.+?):\d+:\d+ › (?P<title>.+?)\s*$")


def listed_tests(text):
    """(file, titles) of each test, in the order Playwright runs and cuts them."""
    return [
        (match["file"], match["title"])
        for match in map(LISTED.match, text.splitlines())
        if match
    ]


def report_durations(folder):
    """Seconds of each test in the HTML reports below a folder; a skipped test takes none."""
    found = {}
    for index in Path(folder).rglob("index.html"):
        data = re.search(
            r"data:application/zip;base64,([A-Za-z0-9+/=]+)",
            index.read_text(encoding="utf-8", errors="replace"),
        )
        if not data:
            continue
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(data.group(1))))
        for name in archive.namelist():
            if name == "report.json":
                continue
            file = json.loads(archive.read(name))
            for test in file["tests"]:
                key = (file["fileName"], " › ".join([*test["path"], test["title"]]))
                found[key] = (
                    0.0
                    if test["outcome"] == "skipped"
                    else sum(result["duration"] for result in test["results"]) / 1000
                )
    return found


def counts_for(seconds, parts):
    """How many consecutive tests each part takes so that the longest part is as short as it can be."""

    def cut(limit):
        counts, total, size = [], 0.0, 0
        for value in seconds:
            if size and total + value > limit:
                counts.append(size)
                total, size = 0.0, 0
            total += value
            size += 1
        return [*counts, size]

    low, high = max(seconds), sum(seconds)
    while high - low > 0.5:
        middle = (low + high) / 2
        low, high = (middle, high) if len(cut(middle)) > parts else (low, middle)
    counts = cut(high)
    return counts + [0] * (parts - len(counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("listing", type=Path)
    parser.add_argument(
        "reports",
        nargs="+",
        type=Path,
        help="one folder of downloaded reports for each run",
    )
    parser.add_argument("--parts", type=int, required=True)
    args = parser.parse_args()
    tests = listed_tests(args.listing.read_text(encoding="utf-8"))
    runs = [report_durations(folder) for folder in args.reports]
    known = {
        test: statistics.median(run[test] for run in runs if test in run)
        for test in tests
        if any(test in run for run in runs)
    }
    if not known:
        raise SystemExit("no listed test has a duration in these reports")
    mean = statistics.mean(known.values())
    seconds = [known.get(test, mean) for test in tests]
    counts = counts_for(seconds, args.parts)
    print(f"{len(tests)} tests, {len(known)} with a measured time")
    start = 0
    for part, count in enumerate(counts, 1):
        print(
            f"part {part}: {count} tests, {sum(seconds[start : start + count]) / 60:.1f} test-minutes"
        )
        start += count
    print("weights: " + ":".join(map(str, counts)))


if __name__ == "__main__":
    main()
