"""Skill-owned passive display; calculations and ordinary exports stay unchanged."""

from __future__ import annotations

import json
import unicodedata
from pathlib import PurePosixPath

from business_report_common import cell_format, format_value

VIEW_SUFFIX = ".view.json"
MAX_BYTES = 1024 * 1024
LABELS = {
    ".pdf": "PDF report",
    ".docx": "Editable Word report",
    ".xlsx": "Excel workbook",
    ".html": "HTML report",
}
TONES = {
    "pass": "positive",
    "warn": "warning",
    "fail": "negative",
    "not_checked": "neutral",
}
CHECK_ATTRIBUTION = "Checked automatically when the report was built"
OMISSION = "Some preview content is omitted because it exceeds presentation limits. The original report and available exports retain the complete content."


class _PreviewLimit(ValueError):
    """A display budget cannot invalidate an independently rendered format."""


def _text(value: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError("Preview text must be authored text.")
    if len(value) > limit:
        raise _PreviewLimit("Preview text exceeds its display limit.")
    return value


def _short(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _reference(name: str, *, sibling: bool = False) -> str:
    if (
        not isinstance(name, str)
        or not name
        or len(name) > 1024
        or any(char in "\\:%?#" or unicodedata.category(char) == "Cc" for char in name)
    ):
        raise ValueError("Preview references must be literal local filenames.")
    if any(not part or part.startswith(".") for part in name.split("/")):
        raise ValueError("Preview references cannot escape their directory.")
    if sibling and ("/" in name or name.lower().endswith(VIEW_SUFFIX)):
        raise ValueError("The primary source must be one ordinary sibling filename.")
    name.encode("utf-8")
    return name


def _subtitle(meta: dict) -> str:
    period = meta["period"]["label"]
    return f"{meta['company']} · {period}" if meta.get("company") else period


def _saved_company_label(report: dict) -> str | None:
    meta = report["meta"]
    label = meta.get("brand", {}).get("company")
    return f"Saved label: {label}" if label and label != meta.get("company") else None


def _base(report: dict, source_name: str, names: list[str]) -> dict:
    if len(names) > 16 or len(set(names)) != len(names):
        raise ValueError("Preview exports must be explicit and unique.")
    export_order = {extension: index for index, extension in enumerate(LABELS)}
    names = sorted(names, key=lambda name: export_order.get(PurePosixPath(name).suffix, len(export_order)))
    meta = report["meta"]
    view = {
        "format": "hartmesh.artifact-view",
        "version": 2,
        "title": meta["title"],
        "subtitle": _subtitle(meta),
        "revision": {"series": source_name.removesuffix(".report.json"), "number": meta["draft"]},
        "primary_source": {"path": _reference(source_name, sibling=True)},
        "destination": {"collection": "Reports"},
        "blocks": [],
        "exports": [
            {
                "path": _reference(name),
                "label": LABELS.get(PurePosixPath(name).suffix, f"Download {name}"),
            }
            for name in names
        ],
    }
    return view


def _fact(kpi: dict, currency: str) -> dict:
    item = {
        "label": _text(kpi["label"], 256),
        "value": _text(format_value(kpi["value"], kpi["format"], currency), 4096),
    }
    delta = kpi.get("delta")
    if delta and delta.get("pct") is not None:
        item["detail"] = _text(
            f"{'+' if delta['pct'] > 0 else ''}{format_value(delta['pct'], 'percent')} vs {delta['vs']}",
            4096,
        )
    if not item["label"]:
        raise ValueError("A preview fact needs its authored label.")
    return item


def _saved_choices(report: dict, receipt: dict) -> list[str]:
    """Describe saved inputs to this build, excluding per-build replacements."""
    saved = receipt.get("preferences", {})
    overridden = (receipt.get("override") or {}).get("preferences", {})
    applied = set(report["meta"].get("preferences_applied", []))
    choices = []
    for field, value in saved.items():
        if field in overridden:
            continue
        if field == "brand":
            for key, colour in value.items():
                if f"brand.{key}" in applied:
                    choices.append(f"{key.capitalize()} colour: {colour}")
        elif field == "exclusions":
            for index, rule in enumerate(value):
                if f"exclusions[{index}]" not in applied:
                    continue
                if isinstance(rule, str):
                    column, _, target = rule.partition("=")
                else:
                    column, target = rule.get("role") or rule["column"], rule["equals"]
                choices.append(f"Exclude rows where {column.strip()} = {target.strip()}")
        elif field in applied and not receipt.get(f"cli_{field}"):
            if field == "charts" and receipt.get("cli_trend_by") == "person":
                # This build chose the split trend explicitly. Preserve only
                # separately saved chart selections present in the resulting draft.
                shown = {chart["id"] for chart in report["charts"]} - {"revenue_by_person_over_time"}
                value = [chart for chart in value if chart in shown]
                if not value:
                    continue
            if isinstance(value, list):
                value = ", ".join(item.replace("_", " ") for item in value) or "none"
            choices.append(f"{field.replace('_', ' ').capitalize()}: {value}")
    return choices


def _preference_block(choices: list[str]) -> dict:
    # Each validated exclusion fits on one line. Split large sets at a choice
    # boundary, retaining every value within the existing v1 fact size limit.
    parts: list[list[str]] = []
    size = 0
    for choice in choices:
        if not parts or size + len(choice) + 1 > 4096:
            parts.append([])
            size = len("Used for this draft")
        parts[-1].append(choice)
        size += len(choice) + 1
    items = []
    start = 1
    for lines in parts:
        end = start + len(lines) - 1
        count = len(choices)
        value = f"{count} saved preference" + ("s" if count != 1 else "")
        if len(parts) > 1:
            value += f" ({start}–{end})"
        items.append({"label": "Report settings", "value": value, "detail": "\n".join(["Used for this draft", *lines])})
        start = end + 1
    return {"type": "facts", "items": items}


def _check_summary(checks: list[dict]) -> str:
    totals = next((check["text"] for check in checks if check["id"] == "totals_reconcile"), "")
    count = sum(check["status"] != "pass" for check in checks)
    if count:
        noun = "thing" if count == 1 else "things"
        return " ".join(part for part in (totals, f"{count} {noun} to check before you use these figures.") if part)
    return totals


def _notice(tone: str, text: str, **fields) -> dict:
    return {"type": "notice", "tone": tone, "text": text, "attribution": CHECK_ATTRIBUTION, **fields}


def _checks(report: dict, *, concise: bool = False) -> list[dict]:
    result = []
    checks = report["checks"]
    summary = _check_summary(checks)
    limit = _short if concise else _text
    if summary:
        result.append(_notice("neutral", limit(summary, 4096), heading="Checks"))
    if concise:
        # Preserve warnings/failures before passing details if the model is huge.
        checks = sorted(
            checks,
            key=lambda check: {"fail": 0, "warn": 1, "not_checked": 2, "pass": 3}[check["status"]],
        )[:32]
    for check in checks:
        result.append(_notice(TONES[check["status"]], limit(check["text"], 4096)))
    return result


def _table(table: dict, heading: str, currency: str) -> dict:
    width = len(table["columns"])
    if not 1 <= width <= 12 or len(table["rows"]) > 200:
        raise _PreviewLimit("The complete table does not fit passive presentation.")
    if any(len(row) != width for row in table["rows"]) or (
        table.get("totals") is not None and len(table["totals"]) != width
    ):
        raise ValueError("Report table dimensions do not agree.")
    result = {
        "type": "table",
        "heading": _text(heading, 256),
        "columns": [
            {
                "label": _text(label, 256),
                "align": "start"
                if table["formats"][index] in ("text", "date")
                else "end",
            }
            for index, label in enumerate(table["columns"])
        ],
        "rows": [
            [
                _text(
                    format_value(
                        value, cell_format(table, row_index, column_index), currency
                    ),
                    4096,
                )
                for column_index, value in enumerate(row)
            ]
            for row_index, row in enumerate(table["rows"])
        ],
    }
    if table.get("totals") is not None:
        result["footer"] = [
            _text(format_value(value, cell_format(table, None, index), currency), 4096)
            for index, value in enumerate(table["totals"])
        ]
    if any(not column["label"] for column in result["columns"]):
        raise ValueError("Table columns require their authored labels.")
    return result


def _inputs(report: dict, limit) -> dict | None:
    inputs = report["meta"].get("inputs", [])
    if len(inputs) > 32 and limit is _text:
        raise _PreviewLimit("Too many preview inputs.")
    if not inputs:
        return None
    return {
        "type": "list",
        "heading": "Inputs",
        "items": [
            limit(
                f"{item['name']} (uploaded {item['uploaded']}, {format_value(item['rows'], 'integer')} rows)",
                4096,
            )
            for item in inputs[:32]
        ],
    }


def _full(view: dict, report: dict, choices: list[str], pictures: dict[str, str]) -> dict:
    _text(view["title"], 256)
    _text(view["subtitle"], 512)
    currency = report["meta"]["currency"]["code"]
    cells = images = 0

    def add(block: dict) -> None:
        nonlocal cells, images
        if block["type"] == "table":
            cells += len(block["columns"]) * (
                1 + len(block["rows"]) + (1 if "footer" in block else 0)
            )
        if block["type"] == "image":
            images += 1
        if len(view["blocks"]) >= 64 or cells > 5000 or images > 32:
            raise _PreviewLimit("Preview document resource budget exceeded.")
        view["blocks"].append(block)

    if report["kpis"]:
        if len(report["kpis"]) > 32:
            raise _PreviewLimit("Too many preview facts.")
        add(
            {"type": "facts", "items": [_fact(kpi, currency) for kpi in report["kpis"]]}
        )
    if label := _saved_company_label(report):
        add({"type": "text", "paragraphs": [_text(label, 4096)]})
    if choices:
        add(_preference_block(choices))
    for block in _checks(report):
        add(block)
    table_headings = {}
    used_headings = set()
    for section in report["sections"]:
        heading = _text(section["heading"], 256)
        if section.get("table"):
            table = _table(section["table"], heading, currency)
            if heading in used_headings:
                table.pop("heading")
            add(table)
            used_headings.add(heading)
            for chart_id in section.get("charts", []):
                table_headings[chart_id] = heading
        for key, kind, limit in (("paragraphs", "text", 16), ("bullets", "list", 32)):
            items = section.get(key, [])
            if not items:
                continue
            if len(items) > limit:
                raise _PreviewLimit("Preview prose list exceeds its display limit.")
            block = {
                "type": kind,
                "paragraphs" if kind == "text" else "items": [
                    _text(item, 4096) for item in items
                ],
            }
            if heading not in used_headings:
                block["heading"] = heading
                used_headings.add(heading)
            add(block)
        if section.get("note"):
            add(_notice("neutral", _text(section["note"], 4096)))
    for chart in report["charts"]:
        chart_id = chart["id"]
        if chart_id not in pictures:
            continue
        title = chart.get("spec", {}).get("title") or chart_id
        lower = title[:1].lower() + title[1:]
        alt = f"Bar chart: {lower.rstrip('.')}."
        if chart_id in table_headings:
            alt += f" The same figures are in the table “{table_headings[chart_id]}”."
        picture = {
            "type": "image",
            "path": _reference(pictures[chart_id]),
            "alt": _short(alt, 256),
        }
        if title not in used_headings:
            picture["heading"] = _text(title, 256)
            used_headings.add(title)
        add(picture)
    if report["notes"]:
        if len(report["notes"]) > 32:
            raise _PreviewLimit("Too many preview caveats.")
        add(
            {
                "type": "list",
                "heading": "Not included",
                "items": [_text(note, 4096) for note in report["notes"]],
            }
        )
    if inputs := _inputs(report, _text):
        add(inputs)
    return view


def _concise(view: dict, report: dict, choices: list[str]) -> dict:
    view["title"] = _short(view["title"], 256)
    view["subtitle"] = _short(view["subtitle"], 512)
    view["blocks"] = [_notice("warning", OMISSION)]
    items = []
    for kpi in report["kpis"][:32]:
        try:
            items.append(_fact(kpi, report["meta"]["currency"]["code"]))
        except _PreviewLimit:
            # Never truncate a displayed number into a different amount.
            continue
    if items:
        view["blocks"].append({"type": "facts", "items": items})
    if label := _saved_company_label(report):
        view["blocks"].append({"type": "text", "paragraphs": [_short(label, 4096)]})
    if choices:
        view["blocks"].append(_preference_block(choices))
    view["blocks"].extend(_checks(report, concise=True))
    return view


def _encode(view: dict) -> bytes:
    if not view["title"]:
        raise ValueError("A preview needs its report title.")
    return (
        json.dumps(view, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def serialize_view(report: dict, source_name: str, names: list[str], preferences: dict | None = None, *, pictures: dict[str, str] | None = None) -> bytes:
    """Return bounded UTF-8 bytes from existing authored/formatter output only."""
    base = _base(report, source_name, names)
    choices = _saved_choices(report, preferences or {})
    try:
        content = _encode(_full(dict(base, blocks=[]), report, choices, pictures or {}))
        if len(content) > MAX_BYTES:
            raise _PreviewLimit("Serialized preview exceeds one MiB.")
        return content
    except _PreviewLimit:
        content = _encode(_concise(dict(base, blocks=[]), report, choices))
        if len(content) > MAX_BYTES:
            raise _PreviewLimit("Even the concise preview exceeds one MiB.")
        return content


def serialize_withheld_view(report: dict) -> bytes:
    title = _short(report["meta"]["title"], 256)
    checks = report["checks"]
    ordered = sorted(checks, key=lambda check: check["status"] != "fail")[:32]
    notices = []
    for check in ordered:
        text = check["text"]
        if check["status"] == "fail":
            text = text.removesuffix(" The report was withheld.")
            if check["id"] == "totals_reconcile":
                # The command retains the complete reconciliation details.
                text = text.split(", the ", 1)[0].removesuffix(".") + "."
        notices.append(_notice(TONES[check["status"]], _short(text, 4096)))
    notices[0]["heading"] = "Checks"
    blocks = [*notices, {
        "type": "list",
        "heading": "What you can do",
        "items": [
            "Export the file again from your job software and attach it here, then ask for the report again.",
            "If the totals still do not match, tell whoever supports this service for you, and give them the two totals above.",
        ],
    }]
    inputs = _inputs(report, _short)
    if inputs:
        blocks.append(inputs)
    return _encode(
        {
            "format": "hartmesh.artifact-view",
            "version": 2,
            "title": title,
            "subtitle": _short(_subtitle(report["meta"]), 512),
            "outcome": "withheld",
            "blocks": blocks,
            "exports": [],
        }
    )
