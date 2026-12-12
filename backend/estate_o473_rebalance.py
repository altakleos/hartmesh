"""Move reviewed test cases to hosted shard 3 in the PR 742 pilot."""

import json
import os
from pathlib import Path

import pytest
from pytest_split.algorithms import LeastDurationAlgorithm
from pytest_split.ipynb_compatibility import ensure_ipynb_compatibility


DESTINATION = 3
MOVE_LISTS = {14: "estate_o473_move_to_3.txt", 6: "estate_o473_move_6_to_3.txt"}


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    splitter = config.pluginmanager.get_plugin("pytestsplitplugin")
    if splitter is None or config.option.splits != 16 or config.option.splitting_algorithm != "least_duration":
        raise pytest.UsageError("The PR 742 rebalance requires the 16-way least-duration split")
    config.pluginmanager.unregister(splitter)
    # Some tests invoke pytest in a child process without shard options.
    # The parent has already parsed its options. Keep the child's original options.
    options = os.environ.get("PYTEST_ADDOPTS", "")
    prefix = "-p estate_o473_rebalance "
    if options.startswith(prefix):
        os.environ["PYTEST_ADDOPTS"] = options.removeprefix(prefix)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    original_items = items[:]
    durations = json.loads(Path(config.option.durations_path).read_text())
    groups = LeastDurationAlgorithm()(config.option.splits, original_items, durations)
    for group in groups:
        ensure_ipynb_compatibility(group, original_items)

    baseline = {}
    for shard, group in enumerate(groups, 1):
        for item in group.selected:
            if item.nodeid in baseline:
                raise pytest.UsageError(f"Baseline assigns {item.nodeid} more than once")
            baseline[item.nodeid] = shard
    collected = {item.nodeid for item in original_items}
    if len(collected) != len(original_items) or set(baseline) != collected:
        raise pytest.UsageError("Baseline does not assign each collected test once")

    moved = set()
    for source, filename in MOVE_LISTS.items():
        requested = Path(__file__).with_name(filename).read_text().splitlines()
        if not requested or len(set(requested)) != len(requested) or moved.intersection(requested):
            raise pytest.UsageError(f"Missing or duplicate test in {filename}")
        wrong_source = sorted(node for node in requested if baseline.get(node) != source)
        if wrong_source:
            raise pytest.UsageError(f"Expected these cases in shard {source}: {wrong_source}")
        moved.update(requested)

    assignments = baseline | dict.fromkeys(moved, DESTINATION)
    shard = config.option.group
    selected = [item for item in original_items if assignments[item.nodeid] == shard]
    deselected = [item for item in original_items if assignments[item.nodeid] != shard]
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)

    receipt = Path("test-results") / f"estate-o473-assignment-{shard}.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps({"assignments": assignments, "selected": [item.nodeid for item in selected]}, sort_keys=True) + "\n")
