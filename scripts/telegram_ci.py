"""Explicit Telegram module selection and offline replay of full JUnit results."""

import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / ".github/telegram-extended.txt"
TESTS = ROOT / "backend/tests"


def extended_modules(manifest=MANIFEST, tests=TESTS):
    """Only reviewed, existing modules. A typo must never become a pattern."""
    names = manifest.read_text(encoding="utf-8").splitlines()
    if not names or names != sorted(set(names)):
        raise ValueError("Expected a sorted, non-empty list of distinct modules")
    for name in names:
        if not re.fullmatch(r"test_telegram_[a-z0-9_]+", name):
            raise ValueError("Invalid Telegram module name")
        path = tests / f"{name}.py"
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or non-regular test module: {name}")
    return set(names)


def options():
    # Keep imports and collection intact. The :: boundary prevents prefix
    # matches. The file shards are planned before and apart from this selection.
    return " ".join(
        f"--deselect=tests/{name}.py::" for name in sorted(extended_modules())
    )


# Telegram modules that look in the repository outside backend/ themselves. Others
# reach deploy/ and skills/ through a helper, and none reaches frontend-hm/, so a
# change of product UI source can be seen by these and by no other Telegram module.
REPOSITORY_READERS = (
    "test_telegram_ci",
    "test_telegram_instance_file_puts",
    "test_telegram_skills",
    "test_telegram_summary_selection",
    "test_telegram_token_pattern",
)


def repository_options(tests=TESTS, readers=REPOSITORY_READERS):
    """Ignore every Telegram module except the reviewed repository readers."""
    modules = sorted(tests.glob("test_telegram_*.py"))
    if any(path.is_symlink() or not path.is_file() for path in modules):
        raise ValueError("Non-regular Telegram test module")
    names = [path.stem for path in modules]
    if not readers or set(readers) - set(names):
        raise ValueError("Missing repository reader module")
    return " ".join(f"--ignore=tests/{name}.py" for name in names if name not in readers)


def report(paths):
    """Measure executed cases and would-be omissions without exposing parameters."""
    extended = extended_modules()
    ran, skipped, failed, seconds = Counter(), Counter(), Counter(), Counter()
    for path in paths:
        for case in ET.parse(path).iter("testcase"):
            module = case.get("classname", "").split(".")
            group = "Other"
            if (
                len(module) >= 2
                and module[0] == "tests"
                and module[1].startswith("test_telegram_")
            ):
                group = "Extended" if module[1] in extended else "Essential"
            if case.find("skipped") is not None:
                skipped[group] += 1
                continue
            ran[group] += 1
            failed[group] += (
                case.find("failure") is not None or case.find("error") is not None
            )
            seconds[group] += float(case.get("time", 0))
    print("### Telegram coverage and cost\n")
    print("| Group | Ran | Skipped | Failed | Seconds | Backend share |")
    print("| --- | ---: | ---: | ---: | ---: | ---: |")
    for group in ("Essential", "Extended", "Other"):
        share = seconds[group] / seconds.total() if seconds.total() else 0
        print(
            f"| {group} | {ran[group]} | {skipped[group]} | {failed[group]} | {seconds[group]:.1f} | {share:.1%} |"
        )
    essential_cost = seconds["Essential"] + seconds["Other"]
    if essential_cost:
        share = seconds["Essential"] / essential_cost
        print(f"\nEssential Telegram share excluding extended cases: {share:.1%}.")
        print("Review the 50% budget across all shards together.")
    if failed["Extended"]:
        print("\nExtended test failed. Investigate before enabling reduced coverage.")
    return failed["Extended"]


if __name__ == "__main__":
    if sys.argv[1:] == ["--options"]:
        # A broken checkout must fail the shard. Shards of one run must not
        # qualify a merge with different selections.
        print(options())
    elif sys.argv[1:] == ["--options", "repository"]:
        print(repository_options())
    elif len(sys.argv) > 2 and sys.argv[1] == "--junit":
        sys.exit(bool(report(sys.argv[2:])))
    else:
        sys.exit("Expected --options, --options repository or --junit FILE ...")
