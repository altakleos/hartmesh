"""Split the test files into shards that each collect only their own files.

`pytest --file-shard INDEX/COUNT` keeps the test files planned for that shard and
ignores the others before importing them. Every pytest process derives the same
plan from the files on disk and the recorded durations, so a file runs in exactly
one shard.

A shard is a run of consecutive files in path order, so a process always holds the
same files in the same order, and a failure caused by an earlier file repeats.
Shard G of N holds exactly shards (G-1)*K+1 to G*K of N*K, which is how one CI job
runs its shard as K processes. The recorded durations only weigh the cuts: a file
without one weighs the mean, and a file the plan never saw is still placed by its
path.

The plan is made from the paths and `--ignore` options the run was given, so two
runs agree only when those are the same. A file named on the command line is
collected by every shard: pytest does not ask about paths it was given.

tests/alone_files.txt lists files that fail beside busy neighbours, for example
because they time a live server. `--alone-files skip` leaves them out, which is
what processes running at once pass. `--alone-files only` keeps nothing else, for
the one process that runs after them. Without the option a listed file runs like
any other.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest

from support import database_twins, one_test

OPTION = "--file-shard"
ALONE_OPTION = "--alone-files"
ALONE_LIST = "tests/alone_files.txt"
DURATIONS_FILE = ".test_durations"


def parse_shard(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([1-9][0-9]*)/([1-9][0-9]*)", value)
    if not match or int(match.group(1)) > int(match.group(2)):
        raise ValueError(f"expected INDEX/COUNT with 1 <= INDEX <= COUNT, received {value!r}")
    return int(match.group(1)), int(match.group(2))


def is_test_file(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def _relative(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def discover(root: Path, targets: Iterable[Path], patterns: Iterable[str], ignored: Iterable[Path] = ()) -> list[str]:
    """Return the test files below the targets as sorted paths relative to the root."""
    patterns = tuple(patterns)
    ignored = {path.resolve() for path in ignored}
    found: set[str] = set()
    for target in targets:
        if target.is_file():
            if is_test_file(target.name, patterns) and target.resolve() not in ignored:
                found.add(_relative(root, target))
            continue
        for directory, names, files in os.walk(target):
            here = Path(directory)
            names[:] = sorted(name for name in names if name != "__pycache__" and not name.startswith(".") and (here / name).resolve() not in ignored)
            found.update(_relative(root, here / name) for name in files if is_test_file(name, patterns) and (here / name).resolve() not in ignored)
    return sorted(found)


def file_weights(files: Iterable[str], durations: Mapping[str, float]) -> dict[str, float]:
    """Sum the recorded seconds of each file. A file with no record weighs the mean."""
    files = sorted(set(files))
    known = dict.fromkeys(files, 0.0)
    recorded: set[str] = set()
    for node, seconds in durations.items():
        path = node.partition("::")[0]
        if path in known:
            known[path] += float(seconds)
            recorded.add(path)
    mean = sum(known[path] for path in recorded) / len(recorded) if recorded else 1.0
    return {path: known[path] if path in recorded else mean for path in files}


def plan(files: Iterable[str], durations: Mapping[str, float], count: int) -> dict[str, int]:
    """Cut the files, in path order, into count consecutive shards of about equal weight.

    A file belongs to the shard that holds the middle of its weight. Whole microseconds
    keep the cuts exact, so the cuts for a count are also cuts for each of its multiples.
    """
    weights = {path: max(1, round(seconds * 1_000_000)) for path, seconds in file_weights(files, durations).items()}
    total = sum(weights.values())
    assignment: dict[str, int] = {}
    before = 0
    for path in sorted(weights):
        assignment[path] = (2 * before + weights[path]) * count // (2 * total) + 1
        before += weights[path]
    return assignment


@dataclass(frozen=True)
class Selection:
    index: int
    count: int
    root: Path
    assignment: Mapping[str, int]
    alone: frozenset[str] = frozenset()
    phase: str | None = None

    def shard_of(self, path: Path) -> int:
        key = _relative(self.root, path)
        planned = self.assignment.get(key)
        if planned is not None:
            return planned
        # The same fraction of the range for every count, so the shard for a count
        # holds the file's shard for each of its multiples.
        return (zlib.crc32(key.encode("utf-8")) * self.count >> 32) + 1

    def _phase_keeps(self, key: str) -> bool:
        return self.phase is None or (key in self.alone) == (self.phase == "only")

    def keeps(self, path: Path) -> bool:
        return self.shard_of(path) == self.index and self._phase_keeps(_relative(self.root, path))

    @property
    def kept(self) -> int:
        return sum(shard == self.index and self._phase_keeps(key) for key, shard in self.assignment.items())


_SELECTION = pytest.StashKey[Selection]()


def _existing(path: str, *bases: Path) -> Path | None:
    for base in bases:
        candidate = base / path
        if candidate.exists():
            return candidate
    return None


def pytest_addoption(parser: pytest.Parser) -> None:
    one_test.add_options(parser)
    parser.addoption(OPTION, dest="file_shard", metavar="INDEX/COUNT", default=None, help="Collect only the test files planned for this shard. The plan weighs each file by its recorded durations.")
    parser.addoption(ALONE_OPTION, dest="alone_files", choices=("skip", "only"), default=None, help=f"With {OPTION}: leave out the files listed in {ALONE_LIST}, or keep only those.")


def alone_files(root: Path) -> frozenset[str]:
    """The listed paths, one a line. A line that starts with # says why the next file is listed."""
    try:
        lines = (root / ALONE_LIST).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return frozenset()
    return frozenset(line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#"))


def pytest_configure(config: pytest.Config) -> None:
    one_test.register(config)
    value = config.getoption("file_shard", None)
    phase = config.getoption("alone_files", None)
    if value is None:
        if phase is not None:
            raise pytest.UsageError(f"{ALONE_OPTION} needs {OPTION}")
        return
    try:
        index, count = parse_shard(value)
    except ValueError as error:
        raise pytest.UsageError(f"{OPTION}: {error}") from error
    root, invoked = config.rootpath, config.invocation_params.dir
    recorded = _existing(str(getattr(config.option, "durations_path", None) or DURATIONS_FILE), invoked, root)
    try:
        durations = json.loads(recorded.read_text(encoding="utf-8")) if recorded else None
    except (OSError, ValueError):
        durations = None
    if not isinstance(durations, dict):
        raise pytest.UsageError(f"{OPTION}: the recorded durations in {DURATIONS_FILE} are missing or unreadable")
    targets = [target for target in (_existing(arg.partition("::")[0], invoked, root) for arg in config.args) if target is not None] or [root]
    ignored = [path for path in (_existing(str(entry), invoked, root) for entry in config.getoption("ignore", None) or ()) if path is not None]
    patterns = config.getini("python_files")
    files = discover(root, targets, patterns, ignored)
    durations = database_twins.weighed(durations, database_twins.mode(), database_twins.stays(root))
    alone = alone_files(root)
    # A listed file that was renamed would quietly rejoin the processes that run at once.
    # So would one spelt otherwise than the plan spells it, from the root with single slashes.
    missing = sorted(path for path in alone if not (root / path).is_file() or not is_test_file(Path(path).name, patterns) or _relative(root, root / path) != path or ".." in Path(path).parts)
    if missing:
        raise pytest.UsageError(f"{ALONE_LIST} lists what is not a test file, or not as the path from the root: {', '.join(missing)}")
    config.stash[_SELECTION] = Selection(index=index, count=count, root=root, assignment=plan(files, durations, count), alone=alone, phase=phase)


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    selection = config.stash.get(_SELECTION, None)
    if selection is None or not collection_path.is_file() or not is_test_file(collection_path.name, config.getini("python_files")):
        return None
    # Only an ignore decision is final. Other paths stay subject to --ignore and the default rules.
    return None if selection.keeps(collection_path) else True


def pytest_report_header(config: pytest.Config) -> str | None:
    selection = config.stash.get(_SELECTION, None)
    if selection is None:
        return None
    phase = {None: "", "skip": ", without the files that run alone", "only": ", only the files that run alone"}[selection.phase]
    return f"file shard {selection.index}/{selection.count}{phase}: {selection.kept} of {len(selection.assignment)} test files"
