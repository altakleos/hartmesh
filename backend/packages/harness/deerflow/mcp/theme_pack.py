"""Load one bounded installation theme snapshot, independent of service availability."""

import hashlib
import json
import re
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from deerflow.mcp.service_pack import _count, _PackReader, _Problem
from deerflow.mcp.theme_record import RecordBuilder, identifier, localized

_INDEX = "themes/themes.json"
_OMIT = "theme left out"


@dataclass
class ThemePack:
    source: str
    state: str = "none"
    default: str | None = None
    revision: str | None = None
    digest: str | None = None
    records: dict = field(default_factory=dict)
    categories: list = field(default_factory=list)
    fonts: dict = field(default_factory=dict)
    left_out: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    total_problems: int = 0
    omitted: bool = False

    @property
    def index(self):
        return {"default": self.default, "categories": self.categories}

    def summary(self):
        prefix = f"product pack themes at {self.source}: "
        if self.state == "none":
            return prefix + "none (no folder themes)"
        problems = _count(self.total_problems, "problem")
        if self.state == "unreadable":
            return prefix + "unreadable; " + problems
        count = len(self.categories)
        offered = _count(len(self.records) + len(self.left_out), "theme")
        selected = self.default or "the product’s own look"
        return (
            prefix + f"format 1, revision {self.revision or 'unset'}, sha256 {self.digest}; "
            f"{offered} in {count} {'category' if count == 1 else 'categories'}, {len(self.left_out)} left out; "
            f"{_count(len(self.fonts), 'font')}; default {selected}; {problems}"
        )

    def report(self, counts, previous=None):
        def row(key):
            return {"theme": key, "accounts": counts[key]}

        absent = counts.keys() - self.records.keys()
        report = {
            "state": self.state,
            "digest": self.digest,
            "default": self.default,
            "offered": len(self.records),
            "left_out": self.left_out,
            "problems": self.problems,
            "not_offered": [row(k) for k in sorted(absent, key=lambda k: (-counts[k], k))[:20]],
        }
        if previous is not None:
            report["lost"] = [row(k) for k in sorted(previous.records.keys() - self.records.keys())]
        attention = self.state == "unreadable" or self.omitted or self.state == "ready" and self.default is None or report.get("lost")
        report["verdict"] = "attention" if attention else "clean"
        return report

    def issue(self, file, field, rule, effect=None):
        self.total_problems += 1
        if self.total_problems > 200:
            self.problems[200:] = ["product pack: themes: " + _count(self.total_problems - 200, "more problem")]
            return
        message = ": ".join(filter(None, ["product pack", file, field, rule]))
        self.problems.append(f"{message}; {effect}" if effect else message)

    def omission(self, file, field, rule, effect=_OMIT):
        # An invalid identifier must affect the verdict without entering the ID list.
        self.omitted = True
        self.issue(file, field, rule, effect)

    def unknown(self, file, count):
        if count:
            verb = "was" if count == 1 else "were"
            self.issue(file, "", f"{_count(count, 'field')} this release does not know {verb} ignored")


def _extra(directory, known):
    try:
        return sum(1 for p in directory.iterdir() if not p.name.startswith(".") and p.name not in known)
    except OSError:
        return 0


class _Catalogue:
    def __init__(self, result, root):
        self.result = result
        self.files = _PackReader(root, False)
        if self.files.real_root != root:
            raise _Problem("resolves outside the pack")
        self.seen = set()
        self.categories = set()
        self.size = 0
        self.hashes = {}

    def load(self):
        doc = self.files.read_json("themes.json")
        if type(doc.get("format")) is not int or doc["format"] != 1:
            raise _Problem("format is not one this release reads")
        categories = doc.get("categories")
        if not isinstance(categories, list):
            raise _Problem("not a list", "categories")
        result = self.result
        result.state = "ready"
        self.hashes.update(self.files.hashes)
        result.unknown(_INDEX, len(doc.keys() - {"format", "default", "categories"}))
        if len(categories) > 24:
            result.omission(_INDEX, "categories", "more than 24 categories", "the rest are not read")
        for n, category in enumerate(categories[:24], 1):
            self.category(category, f"categories.{n}")
        extra = _extra(self.files.root, self.seen | {"themes.json"})
        if extra:
            result.issue("themes", "", f"{extra} {'entry' if extra == 1 else 'entries'} not listed in themes.json")
        default = doc.get("default")
        if identifier(default) and default in result.records and "light" in result.records[default]["versions"]:
            result.default = default
        else:
            result.issue(_INDEX, "default", "names no theme of the pack with a light and a dark version", "the product's own look is the default")
        digest = hashlib.sha256()
        for path, value in sorted(self.hashes.items()):
            digest.update(path.encode() + b"\x00" + value)
        result.digest = digest.hexdigest()[:12]

    def category(self, raw, field):
        category = raw if isinstance(raw, dict) else {}
        key = category.get("id")
        items = category.get("themes")
        try:
            if not identifier(key) or key in ("default", "fonts"):
                raise _Problem("not an identifier", field + ".id")
            if key in self.categories:
                raise _Problem("used more than once", field + ".id")
            name = localized(category.get("name"), field + ".name")
            if not isinstance(items, list):
                raise _Problem("not a list", field + ".themes")
        except _Problem as exc:
            self.result.omission(_INDEX, exc.field, exc.rule, "the category and its themes are left out")
            if isinstance(items, list):
                for theme in items[:200]:
                    if identifier(theme) and theme not in self.seen and len(self.seen) < 200:
                        self.result.left_out.append(theme)
                        self.seen.add(theme)
            return
        self.result.unknown(_INDEX, len(category.keys() - {"name", "themes", "id"}) + len(category["name"]) - 2)
        self.categories.add(key)
        offered = []
        if len(items) > 200:
            self.result.omission(_INDEX, field + ".themes", "more than 200 themes", "the rest are not read")
        for n, theme in enumerate(items[:200], 1):
            where = f"{field}.themes.{n}"
            if not identifier(theme):
                self.result.omission(_INDEX, where, "not an identifier", _OMIT)
            elif theme in ("default", "fonts"):
                self.result.omission(_INDEX, where, "a name the routes use", _OMIT)
            elif theme in self.seen:
                self.result.issue(_INDEX, where, "used more than once", "listed where it stands first")
            elif len(self.seen) >= 200:
                self.result.omission(_INDEX, where, "more than 200 themes", "the rest are not read")
                break
            else:
                self.seen.add(theme)
                record = self.read_record(theme, key)
                if record:
                    offered.append({"id": theme, "name": record["name"], "versions": list(record["versions"])})
        if offered:
            self.result.categories.append({"name": name, "id": key, "themes": offered})

    def read_record(self, theme, category):
        self.files.hashes.clear()
        builder = RecordBuilder(self.files, theme)
        result = self.result
        try:
            record = builder.build(category)
            size = len(json.dumps(record, ensure_ascii=False).encode())
            size += sum(len(v) for k, v in builder.fonts.items() if k not in result.fonts)
            if self.size + size > 16 * 1024 * 1024:
                builder.source = theme
                raise _Problem("more than 16 MiB of fonts and drawings in all")
        except _Problem as problem:
            result.omission("themes/" + builder.source, problem.field, problem.rule, _OMIT)
            result.left_out.append(theme)
            return None
        except (OSError, ValueError, OverflowError, RuntimeError):
            result.omission("themes/" + builder.source, "", "cannot be read", _OMIT)
            result.left_out.append(theme)
            return None
        self.size += size
        self.hashes.update(self.files.hashes)
        result.records[theme] = record
        result.fonts.update(builder.fonts)
        result.unknown("themes/" + builder.source, builder.ignored)
        for key in builder.unsupported:
            result.issue("themes/" + builder.source, key, "is not a word this release draws", "drawn plainer (the pack may be written for a newer release)")
        extra = _extra(self.files.root / theme, {Path(path).name for path in self.files.hashes})
        if extra:
            result.issue("themes/" + theme, "", _count(extra, "file") + " the theme does not name")
        return record


def load_themes(path):
    result = ThemePack(str(path) if path else "unset")
    if path is None:
        return result
    try:
        pack = _PackReader(Path(path), False)
        root = pack.real_root / "themes"
        if not root.is_dir():
            return result
        with suppress(_Problem):
            label = pack.read_json("pack.json").get("revision")
            if isinstance(label, str) and re.fullmatch("[a-zA-Z0-9_.-]{1,40}", label):
                result.revision = label
        _Catalogue(result, root).load()
    except _Problem as problem:
        result.state = "unreadable"
        result.issue(_INDEX, problem.field, problem.rule, "no theme is offered")
    except (OSError, RuntimeError, ValueError, OverflowError):
        result = ThemePack(result.source, "unreadable")
        result.issue(_INDEX, "", "cannot be read", "no theme is offered")
    return result
