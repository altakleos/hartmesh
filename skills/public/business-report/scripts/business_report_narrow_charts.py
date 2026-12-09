"""Make compact report-view raster charts from the existing retained draw data."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from business_report_common import format_value

WIDTH = 656
ROW_HEIGHT = 100
MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 4_000_000


def _chart_rows(data: dict) -> list[tuple[str, float | int]]:
    if data["type"] == "line":
        return [
            (f"{period} · {series['name']}", series["values"][index])
            for index, period in enumerate(data["labels"])
            for series in data["series"]
        ]
    return list(zip(data["labels"], data["values"]))


def _fit_label(label, font, width):
    label = " ".join(label.split())
    if font.getlength(label) <= width:
        return label
    start, end = 0, len(label)
    while end - start > 1:
        middle = (start + end) // 2
        if font.getlength(label[:middle] + "…") <= width:
            start = middle
        else:
            end = middle
    return label[:start].rstrip() + "…"


def draw_view_charts(
    charts: dict[str, dict], directory: Path, primary: str, currency: str
) -> dict[str, str]:
    if not charts:
        return {}
    from matplotlib import get_data_path
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(str(Path(get_data_path()) / "fonts/ttf/DejaVuSans.ttf"), size=25)
    written = {}
    margin = 18
    gap = 10
    for chart_id, data in charts.items():
        rows = _chart_rows(data)
        height = ROW_HEIGHT * len(rows)
        if height == 0 or WIDTH * height > MAX_PIXELS:
            continue
        labels = [format_value(value, data["format"], currency) for _, value in rows]
        label_width = max(font.getlength(label) for label in labels)
        space = WIDTH - 2 * margin - gap - label_width
        if space <= 0:
            continue
        peak = max(abs(value) for _, value in rows)
        image = Image.new("RGB", (WIDTH, height), "white")
        canvas = ImageDraw.Draw(image)
        for index, ((name, value), label) in enumerate(zip(rows, labels)):
            top = index * ROW_HEIGHT + 12
            canvas.text((margin, top), _fit_label(name, font, WIDTH - 2 * margin), "#222222", font=font, anchor="lt")
            share = abs(value) / peak if peak else 0
            width = round(space * share)
            right = margin + width
            if width:
                canvas.rectangle((margin, top + 34, right, top + 70), fill=primary)
            if share > 0.6 and width >= font.getlength(label) + 2 * gap:
                canvas.text((right - gap, top + 52), label, "white", font=font, anchor="rm")
            else:
                canvas.text((right + gap, top + 52), label, "#222222", font=font, anchor="lm")
        result = BytesIO()
        image.save(result, "PNG", optimize=True)
        if result.tell() <= MAX_BYTES:
            filename = f"charts/view/{chart_id}.png"
            path = directory / filename
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(result.getvalue())
            written[chart_id] = filename
    return written
