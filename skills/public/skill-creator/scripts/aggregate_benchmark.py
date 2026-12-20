#!/usr/bin/env python3
"""
Aggregate individual run results into benchmark summary statistics.

Reads grading.json files from run directories and produces:
- run_summary with mean, stddev, min, max for each metric
- delta between with_skill and without_skill configurations

Usage:
    python aggregate_benchmark.py <benchmark_dir>

Example:
    python aggregate_benchmark.py benchmarks/2026-01-15T10-30-00/

The script supports flat eval-N/<config>/grading.json files and two nested layouts:

    Workspace layout (from skill-creator iterations):
    <benchmark_dir>/
    └── eval-N/
        ├── with_skill/
        │   ├── run-1/grading.json
        │   └── run-2/grading.json
        └── without_skill/
            ├── run-1/grading.json
            └── run-2/grading.json

    Legacy layout (with runs/ subdirectory):
    <benchmark_dir>/
    └── runs/
        └── eval-N/
            ├── with_skill/
            │   └── run-1/grading.json
            └── without_skill/
                └── run-1/grading.json
"""

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


DELTA_METHOD = "equal_weight_per_shared_eval"


def calculate_stats(values: list[float]) -> dict:
    """Calculate mean, stddev, min, max for a list of values."""
    if not values:
        return {"mean": 0.0, "stddev": 0.0, "min": 0.0, "max": 0.0}

    n = len(values)
    mean = sum(values) / n

    if n > 1:
        variance = sum((x - mean) ** 2 for x in values) / (n - 1)
        stddev = math.sqrt(variance)
    else:
        stddev = 0.0

    return {
        "mean": round(mean, 4),
        "stddev": round(stddev, 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4)
    }


def _read_timing_number(timing_data: dict, key: str, timing_file: Path) -> int | float | None:
    """Read an optional measurement without admitting invalid values to statistics."""
    value = timing_data.get(key)
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value < 0
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        print(f"Warning: ignoring invalid {key} in {timing_file}; expected a finite non-negative number", file=sys.stderr)
        return None
    return value


def load_run_results(benchmark_dir: Path) -> dict:
    """
    Load all run results from a benchmark directory.

    Returns dict keyed by config name (e.g. "with_skill"/"without_skill",
    or "new_skill"/"old_skill"), each containing a list of run results.
    """
    # Support both layouts: eval dirs directly under benchmark_dir, or under runs/
    for search_dir in (benchmark_dir / "runs", benchmark_dir):
        eval_dirs = sorted(d for d in search_dir.glob("eval-*") if d.is_dir())
        if eval_dirs:
            break
    else:
        print(f"No eval directories found in {benchmark_dir} or {benchmark_dir / 'runs'}", file=sys.stderr)
        return {}

    results: dict[str, list] = {}

    eval_ids = {}
    reserved = set()
    for eval_dir in eval_dirs:
        eval_id = None
        metadata_path = eval_dir / "eval_metadata.json"
        if metadata_path.exists():
            try:
                with open(metadata_path, encoding="utf-8") as mf:
                    metadata = json.load(mf)
                if isinstance(metadata, dict) and type(metadata.get("eval_id")) is int:
                    eval_id = metadata["eval_id"]
            except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
                print(f"Warning: Unable to read {metadata_path}: {e}", file=sys.stderr)

        if eval_id is not None:
            if eval_id in reserved:
                print(f"Duplicate eval_id {eval_id} in {metadata_path}. Give each evaluation a unique ID.", file=sys.stderr)
                return {}
            reserved.add(eval_id)
        eval_ids[eval_dir] = eval_id

    # Metadata takes priority over directory numbers. Only after reserving
    # both can we assign IDs to names without accidentally pairing prompts.
    for directory, declared in eval_ids.items():
        number = directory.name.split("-")[1]
        if declared is None and number.isdecimal() and int(number) not in reserved:
            eval_ids[directory] = int(number)
            reserved.add(int(number))

    next_id = 0
    for eval_dir, eval_id in eval_ids.items():
        if eval_id is None:
            while next_id in reserved:
                next_id += 1
            eval_id = next_id
            next_id += 1

        # Discover config directories dynamically rather than hardcoding names
        for config_dir in sorted(eval_dir.iterdir()):
            if not config_dir.is_dir():
                continue
            run_dirs = [
                (int(d.name.removeprefix("run-")), d)
                for d in sorted(config_dir.glob("run-*"))
                if d.is_dir() and d.name.removeprefix("run-").isdecimal()
            ]
            is_flat = not run_dirs and (config_dir / "grading.json").exists()
            if is_flat:
                # Flat layout (eval-<ID>/<config>/{outputs/,grading.json}) as
                # documented in SKILL.md and grader.md: the config dir is the run.
                run_dirs = [(1, config_dir)]
            # Skip non-config directories (inputs, outputs, etc.)
            if not run_dirs:
                continue
            config = config_dir.name
            if not is_flat:
                results.setdefault(config, [])

            for run_number, run_dir in run_dirs:
                grading_file = run_dir / "grading.json"

                if not grading_file.exists():
                    print(f"Warning: grading.json not found in {run_dir}", file=sys.stderr)
                    continue

                try:
                    with open(grading_file, encoding="utf-8") as f:
                        grading = json.load(f)
                except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
                    print(f"Warning: Unable to read grading data in {grading_file}: {e}", file=sys.stderr)
                    continue

                summary = grading.get("summary", {}) if isinstance(grading, dict) else {}
                pass_rate = summary.get("pass_rate") if isinstance(summary, dict) else None
                if type(pass_rate) not in (int, float) or not 0 <= pass_rate <= 1:
                    print(f"Warning: Missing or invalid grading summary in {grading_file}", file=sys.stderr)
                    continue
                # Extract metrics
                result = {
                    "eval_id": eval_id,
                    "run_number": run_number,
                    "pass_rate": pass_rate,
                    "passed": summary.get("passed"),
                    "failed": summary.get("failed"),
                    "total": summary.get("total"),
                }

                # Read recorded tokens independently of the grading duration.
                timing = grading.get("timing", {})
                if not isinstance(timing, dict):
                    timing = {}
                result["time_seconds"] = _read_timing_number(timing, "total_duration_seconds", grading_file)
                timing_file = run_dir / "timing.json"
                try:
                    if timing_file.exists():
                        with open(timing_file, encoding="utf-8") as tf:
                            timing_data = json.load(tf)
                        if not isinstance(timing_data, dict):
                            print(f"Warning: ignoring non-object timing data in {timing_file}", file=sys.stderr)
                            timing_data = {}
                        duration = _read_timing_number(timing_data, "total_duration_seconds", timing_file)
                        if not result["time_seconds"] and duration is not None:
                            result["time_seconds"] = duration
                        result["tokens"] = _read_timing_number(timing_data, "total_tokens", timing_file)
                except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
                    print(f"Warning: Unable to read timing data in {timing_file}: {e}", file=sys.stderr)

                # Extract metrics if available
                metrics = grading.get("execution_metrics", {})
                if not isinstance(metrics, dict):
                    metrics = {}
                result["tool_calls"] = metrics.get("total_tool_calls", 0)
                # Keep the legacy proxy only when no token count was recorded.
                if result.get("tokens") is None:
                    result["tokens"] = _read_timing_number(metrics, "output_chars", grading_file)
                # Preserve the legacy numeric fields while distinguishing a
                # fallback zero from an actual measurement in both reports.
                result["missing_metrics"] = [key for key in ("time_seconds", "tokens") if result[key] is None]
                for key in result["missing_metrics"]:
                    result[key] = 0
                result["errors"] = metrics.get("errors_encountered", 0)

                # Extract expectations — viewer requires fields: text, passed, evidence
                raw_expectations = grading.get("expectations", [])
                raw_expectations = [exp for exp in raw_expectations if isinstance(exp, dict)] if isinstance(raw_expectations, list) else []
                for exp in raw_expectations:
                    if "text" not in exp or "passed" not in exp:
                        print(f"Warning: expectation in {grading_file} missing required fields (text, passed, evidence)", file=sys.stderr)
                result["expectations"] = raw_expectations

                # Extract notes from user_notes_summary
                notes_summary = grading.get("user_notes_summary", {})
                notes = []
                if isinstance(notes_summary, dict):
                    for field in ("uncertainties", "needs_review", "workarounds"):
                        items = notes_summary.get(field)
                        if isinstance(items, list):
                            notes.extend(items)
                result["notes"] = notes

                results.setdefault(config, []).append(result)

    if "with_skill" in results:
        return dict(sorted(results.items(), key=lambda item: item[0] != "with_skill"))
    return results


def shared_eval_ids(results: dict) -> set:
    """Eval IDs with accepted runs in both of the compared (first two) configs."""
    compared = list(results.values())[:2]
    if len(compared) < 2:
        return set()
    return {r["eval_id"] for r in compared[0]} & {r["eval_id"] for r in compared[1]}


def aggregate_results(results: dict, *, coverage: dict | None = None) -> dict:
    """
    Aggregate run results into summary statistics.

    Returns run_summary with stats for each configuration and delta.
    """
    run_summary = {}
    configs = list(results.keys())

    for config in configs:
        runs = results.get(config, [])

        if not runs:
            run_summary[config] = {
                "pass_rate": {"mean": 0.0, "stddev": 0.0, "min": 0.0, "max": 0.0},
                "time_seconds": {"mean": 0.0, "stddev": 0.0, "min": 0.0, "max": 0.0},
                "tokens": {"mean": 0, "stddev": 0, "min": 0, "max": 0}
            }
            continue

        pass_rates = [r["pass_rate"] for r in runs]

        run_summary[config] = {
            "pass_rate": calculate_stats(pass_rates),
        }
        for key in ("time_seconds", "tokens"):
            stats = calculate_stats([r.get(key, 0) for r in runs])
            measured = [r[key] for r in runs if key in r and key not in r.get("missing_metrics", ())]
            if len(measured) != len(runs):
                stats["measured"] = calculate_stats(measured) if measured else None
            run_summary[config][key] = stats

    # Calculate delta between the first two configs, using only the evals both
    # of them measured: different prompts are not a comparison. Each eval counts
    # once per side, so uneven repeat counts do not change its weight.
    shared = shared_eval_ids(results)
    if not shared:
        run_summary["delta"] = {}
        return run_summary

    def eval_means(config: str, key: str) -> dict:
        by_eval = {}
        for run in results[config]:
            if run["eval_id"] in shared and key in run and key not in run.get("missing_metrics", ()):
                by_eval.setdefault(run["eval_id"], []).append(run[key])
        return {eid: sum(values) / len(values) for eid, values in by_eval.items()}

    delta = {}
    for key, precision in (("pass_rate", 2), ("time_seconds", 1), ("tokens", 0)):
        left, right = (eval_means(config, key) for config in configs[:2])
        paired = sorted(left.keys() & right.keys())
        if paired:
            if coverage is not None:
                coverage[key] = paired
            difference = sum(left[eid] - right[eid] for eid in paired) / len(paired)
            delta[key] = f"{difference:+.{precision}f}"
    run_summary["delta"] = delta
    return run_summary


def generate_benchmark(benchmark_dir: Path, skill_name: str = "", skill_path: str = "") -> dict:
    """
    Generate complete benchmark.json from run results.
    """
    results = load_run_results(benchmark_dir)
    coverage = {}
    run_summary = aggregate_results(results, coverage=coverage)

    # Build runs array for benchmark.json
    runs = []
    for config in results:
        for result in results[config]:
            runs.append({
                "eval_id": result["eval_id"],
                "configuration": config,
                "run_number": result["run_number"],
                "result": {
                    "pass_rate": result["pass_rate"],
                    **({"missing_metrics": result["missing_metrics"]} if result["missing_metrics"] else {}),
                    "passed": result["passed"],
                    "failed": result["failed"],
                    "total": result["total"],
                    "time_seconds": result["time_seconds"],
                    "tokens": result.get("tokens", 0),
                    "tool_calls": result.get("tool_calls", 0),
                    "errors": result.get("errors", 0)
                },
                "expectations": result["expectations"],
                "notes": result["notes"]
            })

    eval_ids = sorted({run["eval_id"] for run in runs})
    run_counts = Counter((run["eval_id"], run["configuration"]) for run in runs)
    counts_by_eval = {
        eval_id: {config: run_counts[eval_id, config] for config in results}
        for eval_id in eval_ids
    }
    observed_counts = {count for counts in counts_by_eval.values() for count in counts.values()}
    uniform_count = next(iter(observed_counts)) if len(observed_counts) == 1 else None

    # Record which evals the delta covers when it leaves some of them out
    shared = shared_eval_ids(results)
    different_coverage = any(set(ids) != shared for ids in coverage.values())
    delta_eval_ids = sorted(shared) if shared and len(shared) < len(eval_ids) else None

    benchmark = {
        "metadata": {
            "skill_name": skill_name or "<skill-name>",
            "skill_path": skill_path or "<path/to/skill>",
            "executor_model": "<model-name>",
            "analyzer_model": "<model-name>",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "evals_run": eval_ids,
            "runs_per_configuration": uniform_count,
            "delta_method": DELTA_METHOD,
            **({"run_counts_by_eval": counts_by_eval} if len(observed_counts) > 1 else {}),
            **({"delta_evals_by_metric": coverage} if different_coverage else {}),
            **({"delta_eval_ids": delta_eval_ids} if delta_eval_ids else {}),
        },
        "runs": runs,
        "run_summary": run_summary,
        "notes": []  # To be filled by analyzer
    }

    return benchmark


def _markdown_text(value: object) -> str:
    """Keep user text on a single line and inside its table cell or list item."""
    text = " ".join(str(value).splitlines())
    if all(part.isalnum() for part in text.split("_")):
        return text
    return "".join("\\" + char if char in "\\`*_{}[]()<>#+!|~&.-" else char for char in text)


def generate_markdown(benchmark: dict) -> str:
    """Generate human-readable benchmark.md from benchmark data."""
    metadata = benchmark["metadata"]
    run_summary = benchmark["run_summary"]
    delta_label = (
        "Delta (equal weight per shared eval)"
        if metadata.get("delta_method") == DELTA_METHOD
        else "Delta"
    )

    # Determine config names (excluding "delta")
    configs = [k for k in run_summary if k != "delta"]
    config_a = configs[0] if len(configs) >= 1 else "config_a"
    config_b = configs[1] if len(configs) >= 2 else "config_b"
    label_a = config_a.replace("_", " ").title()
    label_b = config_b.replace("_", " ").title()

    evals = ", ".join(map(str, metadata["evals_run"]))
    uniform_count = metadata["runs_per_configuration"]
    if uniform_count is not None:
        run_label = "run" if uniform_count == 1 else "runs"
        evals += f" ({uniform_count} {run_label} each per configuration)"
    else:
        counts_by_eval = metadata.get("run_counts_by_eval", {})
        for eval_id, counts in counts_by_eval.items():
            breakdown = ", ".join(f"{_markdown_text(config)}={count}" for config, count in counts.items())
            evals += f"\n- Eval {eval_id}: {breakdown}"

    lines = [
        f"# Skill Benchmark: {_markdown_text(metadata['skill_name'])}",
        "",
        f"**Model**: {_markdown_text(metadata['executor_model'])}",
        f"**Date**: {metadata['timestamp']}",
        f"**Evals**: {evals}",
        "",
        "## Summary",
        "",
        f"| Metric | {_markdown_text(label_a)} | {_markdown_text(label_b)} | {delta_label} |",
        "|--------|------------|---------------|-------|",
    ]

    a_summary = run_summary.get(config_a, {})
    b_summary = run_summary.get(config_b, {})
    delta = run_summary.get("delta", {})

    measured = {run["configuration"] for run in benchmark["runs"]}

    def display(config, summary, key, precision, unit):
        stats = summary.get(key, {})
        stats = stats.get("measured", stats)
        if config not in measured or not stats:
            return "—"
        scale = 100 if unit == "%" else 1
        return " ± ".join(f"{stats[field] * scale:.{precision}f}{unit}" for field in ("mean", "stddev"))

    for label, key, precision, unit in (("Pass Rate", "pass_rate", 0, "%"), ("Time", "time_seconds", 1, "s"), ("Tokens", "tokens", 0, "")):
        left = display(config_a, a_summary, key, precision, unit)
        right = display(config_b, b_summary, key, precision, unit)
        change = delta.get(key, "—")
        if key == "time_seconds" and key in delta:
            change += "s"
        lines.append(f"| {label} | {left} | {right} | {change} |")

    if metadata.get("delta_evals_by_metric"):
        lines.extend(["", "Configuration averages can include additional runs."])
        for key, label in (("pass_rate", "Pass rate compares"), ("time_seconds", "Time compares"), ("tokens", "Tokens compare")):
            ids = metadata["delta_evals_by_metric"].get(key)
            if ids:
                lines.append(f"{label} evals {', '.join(map(str, ids))}.")
    elif metadata.get("delta_eval_ids"):
        covered = ", ".join(map(str, metadata["delta_eval_ids"]))
        lines.extend(["", f"Delta covers only the evals measured in both configurations: {covered}."])

    if not delta:
        lines.extend(["", "Comparison incomplete: delta omitted until both configurations have accepted runs for the same eval."])

    # Notes section
    if benchmark.get("notes"):
        lines.extend([
            "",
            "## Notes",
            ""
        ])
        for note in benchmark["notes"]:
            lines.append(f"- {_markdown_text(note)}")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Aggregate benchmark run results into summary statistics"
    )
    parser.add_argument(
        "benchmark_dir",
        type=Path,
        help="Path to the benchmark directory"
    )
    parser.add_argument(
        "--skill-name",
        default="",
        help="Name of the skill being benchmarked"
    )
    parser.add_argument(
        "--skill-path",
        default="",
        help="Path to the skill being benchmarked"
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        help="Output path for benchmark.json (default: <benchmark_dir>/benchmark.json)"
    )

    args = parser.parse_args()

    if not args.benchmark_dir.exists():
        print(f"Directory not found: {args.benchmark_dir}", file=sys.stderr)
        sys.exit(1)

    # Generate benchmark
    benchmark = generate_benchmark(args.benchmark_dir, args.skill_name, args.skill_path)

    # Refuse to write an all-zero benchmark when no run results were loaded
    if not benchmark["runs"]:
        print(f"No run results found in {args.benchmark_dir}; nothing to aggregate", file=sys.stderr)
        sys.exit(1)

    # Determine output paths
    output_json = args.output or (args.benchmark_dir / "benchmark.json")
    output_md = output_json.with_suffix(".md")

    # Write benchmark.json
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(benchmark, f, indent=2)
    print(f"Generated: {output_json}")

    # Write benchmark.md
    markdown = generate_markdown(benchmark)
    with open(output_md, "w", encoding="utf-8") as f:
        f.write(markdown)
    print(f"Generated: {output_md}")

    # Print summary
    run_summary = benchmark["run_summary"]
    configs = [k for k in run_summary if k != "delta"]
    delta = run_summary.get("delta", {})

    print("\nSummary:")
    measured = {run["configuration"] for run in benchmark["runs"]}
    for config in configs:
        label = config.replace("_", " ").title()
        pr = run_summary[config]["pass_rate"]["mean"]
        print(f"  {label}: {pr*100:.1f}% pass rate" if config in measured else f"  {label}: —")
    print(f"  Delta:         {delta.get('pass_rate', '—')}")


if __name__ == "__main__":
    main()
