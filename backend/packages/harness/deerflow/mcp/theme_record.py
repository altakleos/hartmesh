"""Validate a theme and prepare a browser record. Diagnostics use schema keys only."""

import re
import struct
from contextlib import contextmanager

from deerflow.mcp.service_pack import _FORBIDDEN, _ID_PATTERN, _Problem
from deerflow.mcp.theme_drawing import compile_drawing

_LAYER_OPTIONS = {
    "shape": "crisp soft round",
    "corners": "square big drop petal slant leaf tabs arch",
    "cards": "outline fill shadow cushion lift hard raised double dash stitch glass rule inset bevel neon stack frame band gloss tab plate",
    "card-line": "control action text",
    "message": "tint solid outline rule prompt glass note stamp neon bevel double gloss tape ticket caption shade",
    "answer": "plain card",
    "bar-line": "plain none",
    "contrast": "high",
}
_REQUIRED = {"shape": "soft", "cards": "outline", "message": "tint"}
_PALETTE = "page surface sunken bubble text quiet-text placeholder line control action on-action action-soft ok ok-bg warn warn-bg bad bad-bg".split()
_TINTS = {"pattern": ["ink"], "outline": ["ink", "away"], "edge": ["ink", "second"], "picture": ["ink", "mid", "soft"]}
_ON_PAGE = "text quiet-text placeholder action ok warn bad".split()
_BACKGROUNDS = {
    "text": "page surface sunken bubble action-soft ok-bg warn-bg bad-bg",
    "quiet-text": "page surface sunken bubble action-soft",
    "placeholder": "surface page sunken",
    "action": "page surface sunken action-soft",
    "on-action": "action",
    **{state: f"{state}-bg surface page sunken" for state in ("ok", "warn", "bad")},
    "control": "surface page sunken",
}


def identifier(value):
    return isinstance(value, str) and _ID_PATTERN.fullmatch(value) is not None


def localized(raw, field):
    if not isinstance(raw, dict) or not {"en", "zh"} <= raw.keys():
        raise _Problem("both en and zh are needed", field)
    name = {}
    for key in ("en", "zh"):
        text = raw[key]
        label = f"{field}.{key}"
        if not isinstance(text, str):
            raise _Problem("not text", label)
        text = text.strip()
        if not any(map(str.isalnum, text)):
            raise _Problem("holds no letter or digit" if text else "empty", label)
        if len(text) > 60:
            raise _Problem("longer than 60 characters", label)
        if _FORBIDDEN.search(text) or "\u061c" in text or "\u2060" in text:
            raise _Problem("more than one line, or a control or reordering character", label)
        name[key] = text
    return name


def _range(value, field, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise _Problem(f"is not from {minimum} to {maximum}", field)
    return value


def _weight(value, field):
    if value not in range(100, 901, 100):
        raise _Problem("is not a weight from 100 to 900", field)


def _colour(value, field):
    if not isinstance(value, str) or not re.fullmatch("#[0-9A-Fa-f]{6}", value):
        raise _Problem("is not a colour of six digits", field)
    return value


def _luminance(rgb):
    channels = [int(rgb[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(a, b):
    dark, light = sorted((_luminance(a), _luminance(b)))
    return (0.05 + light) / (0.05 + dark)


def _wrong_mode(colour, mode):
    return _luminance(colour) < 0.6 if mode == "light" else _luminance(colour) > 0.12


def _woff2(data):
    if len(data) <= 48 or data[:8] not in (b"wOF2OTTO", b"wOF2\x00\x01\x00\x00"):
        return False
    length, count, expanded, compressed = struct.unpack_from(">IH2xII", data, 8)
    return length == len(data) and 1 <= count <= 64 and 0 < expanded <= 2**20 and 0 < compressed <= length - 48


class RecordBuilder:
    def __init__(self, reader, theme):
        self.reader = reader
        self.theme = theme
        self.source = f"{theme}/theme.json"
        self.ignored = 0
        self.unsupported = []
        self.fonts = {}

    @contextmanager
    def asset(self, file, limit):
        original = self.source
        self.source = f"{self.theme}/{file}"
        data, _, _ = self.reader.read(self.source, limit * 1024, f"larger than {limit} KiB")
        yield data
        self.source = original

    def select(self, obj, keys, field="", required=()):
        if not isinstance(obj, dict) or not set(required) <= obj.keys():
            if required:
                raise _Problem("needs " + " and ".join(required), field)
            raise _Problem("not a JSON object", field)
        self.ignored += len(obj.keys() - set(keys))
        return {key: obj[key] for key in keys if key in obj}

    def choice(self, value, options, field, fallback=None):
        if not identifier(value):
            raise _Problem("is not a word", field)
        if value in options.split():
            return value
        self.unsupported.append(field)
        return fallback

    def build(self, category):
        doc = self.select(self.reader.read_json(self.source), [*_LAYER_OPTIONS, "line-width", "icons", "name", "faces", "type", "light", "dark"])
        name = localized(doc.get("name"), "name")
        self.ignored += len(doc["name"]) - 2
        layers = {}
        for key in _REQUIRED:
            if key not in doc:
                raise _Problem("missing", key)
        for key, options in _LAYER_OPTIONS.items():
            if key in doc:
                choice = self.choice(doc[key], options, key, _REQUIRED.get(key))
                if choice:
                    layers[key] = choice
        if "line-width" in doc:
            value = doc["line-width"]
            if isinstance(value, bool) or value not in (1, 1.5, 2):
                raise _Problem("is not 1, 1.5 or 2", "line-width")
            layers["line-width"] = value
        if "icons" in doc:
            icon = self.select(doc["icons"], ["weight", "ends"], "icons", ("weight", "ends"))
            layers["icons"] = {"weight": _range(icon["weight"], "icons.weight", 1, 2.5), "ends": self.choice(icon["ends"], "round square butt", "icons.ends", "round")}
        faces, typography = self.typography(doc)
        if not isinstance(doc.get("dark"), dict):
            raise _Problem("missing", "dark")
        versions = {mode: self.version(doc[mode], mode, layers) for mode in ("light", "dark") if mode in doc}
        return {"id": self.theme, "category": category, "name": name, "layers": layers, "faces": faces, "type": typography, "versions": versions}

    def typography(self, doc):
        styles = ["heading", "names", "text", "title"]
        flags = ["heading-capitals", "label-capitals"]
        sizes = {"heading-spacing": (-0.05, 0.2), "title-size": (0.8, 1.2)}
        specs = doc.get("faces", {})
        if not isinstance(specs, dict):
            raise _Problem("not a JSON object", "faces")
        typography = self.select(doc.get("type", {}), [*styles, *flags, *sizes, "heading-weight"], "type")
        if len(specs) > 2:
            raise _Problem("more than 2 faces", "faces")
        faces = {}
        for i, (name, spec) in enumerate(specs.items(), 1):
            field = f"faces.{i}"
            if not identifier(name) or name in ("product", "default", "fonts"):
                raise _Problem("not an identifier", field)
            face = self.select(spec, ["like", "files"], field, ("like", "files"))
            family = self.choice(face["like"], "sans serif mono", field + ".like", "sans")
            files = face["files"]
            if not isinstance(files, list) or not 1 <= len(files) <= 8:
                raise _Problem("needs 1 to 8 files", field + ".files")
            used = set()
            faces[name] = {"like": family, "files": [self.font(item, f"{field}.files.{n}", used) for n, item in enumerate(files, 1)]}
        used = set()
        for style in styles:
            if style in typography:
                ref = typography[style]
                if not isinstance(ref, str) or ref not in faces and (style, ref) != ("title", "product"):
                    raise _Problem("is not a face of this theme", "type." + style)
                used.add(ref)
        if faces.keys() - used:
            raise _Problem("a face that type does not use", "faces")
        for key, bounds in sizes.items():
            if key in typography:
                _range(typography[key], "type." + key, *bounds)
        if "heading-weight" in typography:
            _weight(typography["heading-weight"], "type.heading-weight")
        for key in flags:
            if key in typography and not isinstance(typography[key], bool):
                raise _Problem("is not true or false", "type." + key)
        return faces, typography

    def font(self, item, field, used):
        spec = self.select(item, ["file", "weight", "italic"], field, ("file", "weight"))
        file = spec["file"]
        if not isinstance(file, str) or not file.endswith(".woff2") or not identifier(file[:-6]):
            raise _Problem("is not the name of a WOFF2 file", field + ".file")
        weight, italic = spec["weight"], spec.get("italic", False)
        _weight(weight, field + ".weight")
        if not isinstance(italic, bool):
            raise _Problem("is not true or false", field + ".italic")
        if (weight, italic) in used:
            raise _Problem("two files for one weight", field)
        used.add((weight, italic))
        with self.asset(file, 64) as data:
            if not _woff2(data):
                raise _Problem("not a WOFF2 font")
            key = self.reader.hashes[self.source].hex()[:32]
            self.fonts[key] = data
        return {"font": key, "weight": weight, "italic": italic}

    def palette(self, obj, keys, field):
        values = self.select(obj, keys, field)
        for name in keys:
            if name not in values:
                raise _Problem("missing", field + "." + name)
            values[name] = _colour(values[name], field + "." + name).lower()
        return values

    def version(self, raw, mode, layers):
        version = self.select(raw, ["colours", "bar", "double-line", "wash", "clouds", "glow", *_TINTS], mode)
        palette = self.palette(version.get("colours"), _PALETTE, mode + ".colours")
        version["colours"] = palette
        high = layers.get("contrast") == "high"

        def check(fg, bg, label, control=False):
            threshold = (4.5 if control else 7) if high else (3 if control else 4.5)
            value = _ratio(fg, bg)
            if value < threshold:
                raise _Problem(f"{label}: {value:.2f} to 1, needs {threshold}", mode)

        def ground(bg, label, controls=True):
            for fg in _ON_PAGE:
                check(palette[fg], bg, f"{fg} on {label}")
            if controls:
                check(palette["control"], bg, "control on " + label, True)

        if _wrong_mode(palette["page"], mode):
            raise _Problem(f"the page is not {mode}", mode + ".colours.page")
        for fg, backgrounds in _BACKGROUNDS.items():
            for bg in backgrounds.split():
                check(palette[fg], palette[bg], f"{fg} on {bg}", fg == "control")
        bar_text = {"text": "text", "quiet": "quiet text"}
        if "bar" in version:
            bar = self.palette(version["bar"], ["ground", "text", "quiet", "raised", "line"], mode + ".bar")
            version["bar"] = bar
            for fg, label in bar_text.items():
                for bg, desc in (("ground", "ground"), ("raised", "raised ground")):
                    check(bar[fg], bar[bg], f"the bar's {label} on its {desc}")
        for key in ("double-line", "wash"):
            if key in version:
                _colour(version[key], mode + "." + key)
        for key in ("clouds", "glow"):
            if key in version and version[key] is not True:
                raise _Problem("is not true", mode + "." + key)
        if "wash" in version:
            ground(version["wash"], "the far end of the wash")
            if _wrong_mode(version["wash"], mode):
                raise _Problem(f"is not {mode}", mode + ".wash")
        if "clouds" in version:
            if "wash" not in version:
                raise _Problem("needs a wash", mode + ".clouds")
            for bg in ("bubble", "action-soft"):
                ground(palette[bg], "a cloud")
        panel = version.get("bar", {}).get("ground", palette["sunken"])
        for kind in _TINTS:
            if kind not in version:
                continue
            field = mode + "." + kind
            version[kind], tones = self.drawing(version, kind, field, panel)
            if kind == "picture":
                self.picture(tones, panel, field)
            elif kind == "outline":
                for tone, value in tones.items():
                    for fg, label in bar_text.items():
                        check(version["bar"][fg], value, f"the bar's {label} on the outline's {tone}")
            elif kind == "pattern":
                ground(tones["ink"], "the pattern", False)
        if high and ({"wash", "pattern", "picture"} & version.keys() or "glass" in (layers["cards"], layers["message"])):
            raise _Problem("a theme of high contrast has no pattern, wash, picture or glass", mode)
        return version

    def drawing(self, version, kind, field, panel):
        keys = ["file", *_TINTS[kind]]
        if kind == "outline":
            keys.append("covers")
        spec = self.select(version[kind], keys, field)
        file = spec.get("file")
        if not isinstance(file, str) or not file.endswith(".svg") or not identifier(file[:-4]):
            raise _Problem("is not the name of a drawing", field + ".file")
        if kind == "outline":
            if "bar" not in version:
                raise _Problem("needs a bar with a colour of its own", field)
            covers = self.choice(spec.get("covers", "foot"), "foot all", field + ".covers", "foot")
        tones = {k: _colour(spec[k], field + "." + k).lower() for k in _TINTS[kind] if k in spec}
        with self.asset(file, 16) as data:
            result, used = compile_drawing(data, kind, tones | ({"ground": panel} if kind == "picture" else {}))
        if tones.keys() - used:
            raise _Problem("gives a colour the drawing does not use", field)
        if kind == "pattern" and not tones:
            raise _Problem("missing", field + ".ink")
        if kind == "outline":
            result["covers"] = covers
        return result, tones

    @staticmethod
    def picture(tones, panel, field):
        limits = (1.3, 1.17, 1.09) if _luminance(panel) > 0.18 else (1.5, 1.27, 1.13)
        for key, maximum in zip(_TINTS["picture"], limits, strict=True):
            if key in tones:
                ratio = _ratio(tones[key], panel)
                if ratio > maximum + 0.005:
                    raise _Problem(f"is {ratio:.2f} to 1 from the side panel, at most {maximum}", field + "." + key)
                if ratio < 1.03:
                    raise _Problem("cannot be told from the side panel", field + "." + key)
