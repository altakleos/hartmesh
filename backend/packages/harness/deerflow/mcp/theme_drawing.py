"""Compile a restricted set of drawing instructions into standalone backgrounds."""

import re
from xml.etree import ElementTree

from deerflow.mcp.service_pack import _Problem

_NS = "http://www.w3.org/2000/svg"
_NUMBER = r"-?(?:[0-9]{1,4}|[0-9]{0,4}\.[0-9]{1,4})"
_COLOUR = r"(?:#[A-Fa-f0-9]{6}|var\(--[a-z]{1,10}\))"
_LABEL = r"[a-z][a-z0-9]{0,9}"
_PAINT = rf"none|{_COLOUR}|url\(#{_LABEL}\)"
_STYLE = {
    "fill": _PAINT,
    "stroke": _PAINT,
    "stroke-width": _NUMBER,
    "stroke-opacity": _NUMBER,
    "fill-opacity": _NUMBER,
    "stroke-linecap": "round|square|butt",
    "stroke-linejoin": "round|bevel|miter",
    "fill-rule": "nonzero|evenodd",
    "stroke-dasharray": rf"{_NUMBER}(?:[ ,]+{_NUMBER}){{0,7}}",
    "transform": rf"(?:(?:scale|rotate|translate)\({_NUMBER}(?:[ ,]+{_NUMBER}){{0,2}}\) ?){{1,3}}",
}
_ATTRIBUTES = {
    "g": _STYLE,
    "circle": {**_STYLE, **dict.fromkeys(("cx", "cy", "r"), _NUMBER)},
    "ellipse": {**_STYLE, **dict.fromkeys(("cx", "cy", "rx", "ry"), _NUMBER)},
    "rect": {**_STYLE, **dict.fromkeys(("x", "y", "width", "height", "rx", "ry"), _NUMBER)},
    "path": {**_STYLE, "d": r"[0-9MmZzLlHhVvCcSsQqTtAa .,\-]{1,12000}"},
    "linearGradient": {"id": _LABEL, **dict.fromkeys(("x1", "x2", "y1", "y2"), _NUMBER)},
    "stop": {"offset": _NUMBER, "stop-opacity": _NUMBER, "stop-color": _COLOUR},
}
_BAD_ELEMENT = "a part this release does not accept"
_BAD_ATTR = "an attribute this release does not accept"
_BAD_VALUE = "a value this release does not accept"
_BAD_SIZE = "a size this release does not accept"
_BAD_XML = "not a drawing this release accepts"


def _canvas(root, kind):
    if root.tag != f"{{{_NS}}}svg":
        raise _Problem(_BAD_XML)
    size = {}
    for key, value in root.items():
        if key == "style":
            if not re.fullmatch(r"(?:--[a-z]{1,10}:#[a-fA-F0-9]{6};?){1,6}", value):
                raise _Problem("a style that is more than sample colours")
        elif key in ("width", "height"):
            if (kind, key, value) == ("outline", "width", "100%"):
                size[key] = value
            elif re.fullmatch(_NUMBER, value) and 1 <= float(value) <= 600:
                size[key] = float(value)
            else:
                raise _Problem(_BAD_SIZE)
        elif key == "viewBox":
            if not re.fullmatch(" ".join([_NUMBER] * 4), value):
                raise _Problem(_BAD_SIZE)
        elif (key, value) not in (("fill", "none"), ("preserveAspectRatio", "xMidYMax slice")):
            raise _Problem(_BAD_ATTR)
    if kind == "picture":
        if size or root.get("viewBox") != "0 0 360 120":
            raise _Problem("a picture is drawn on 360 by 120 and gives no size")
        if root.get("fill") != "none":
            raise _Problem(_BAD_ATTR)
    elif len(size) != 2 or "viewBox" not in root.attrib:
        raise _Problem("needs a width, a height and a viewBox")
    elif kind == "edge" and size["height"] > 24:
        raise _Problem("an edge is at most 24 high")
    if size.get("width") == "100%" and not root.get("preserveAspectRatio"):
        raise _Problem(_BAD_ATTR)
    return size


class _Compiler:
    def __init__(self, kind, colours):
        self.kind = kind
        self.colours = colours
        self.used = set()
        self.definitions = set()
        self.links = set()
        self.count = 0

    def attribute(self, tag, key, value):
        form = _ATTRIBUTES[tag].get(key)
        if form is None:
            raise _Problem(_BAD_ATTR)
        if not re.fullmatch(form, value):
            raise _Problem(_BAD_VALUE)
        if key == "d" and re.search("[0-9]{5}", value):
            raise _Problem(_BAD_VALUE)
        if key == "stroke-dasharray" and sum(map(float, re.split("[ ,]+", value))) < 1:
            raise _Problem(_BAD_VALUE)
        if key == "id":
            if value in self.definitions:
                raise _Problem("a name used twice")
            self.definitions.add(value)
        if value.startswith("var("):
            name = value[6:-1]
            if name not in self.colours:
                raise _Problem("a colour the theme does not give")
            self.used.add(name)
            return self.colours[name]
        if value.startswith("url("):
            self.links.add(value[5:-1])
        if value.startswith("#") and self.kind != "edge":
            if self.kind == "picture":
                raise _Problem("a picture is drawn in the side panel's tones and no other colour")
            raise _Problem("a colour of its own, which text is not checked on")
        return value

    def children(self, node, parent, depth=1, painted=False):
        if (node.text or "").strip():
            raise _Problem("a drawing holds no text")
        for child in node:
            self.count += 1
            ns, _, tag = child.tag.partition("}")
            if ns != "{" + _NS or tag not in _ATTRIBUTES or self.count > 600 or depth > 6:
                raise _Problem(_BAD_ELEMENT)
            if (child.tail or "").strip() or (child.text or "").strip():
                raise _Problem("a drawing holds no text")
            if parent not in ("svg", "g", "linearGradient") or (parent == "linearGradient") != (tag == "stop"):
                raise _Problem(_BAD_ELEMENT)
            attrs = {k: self.attribute(tag, k, v) for k, v in child.items()}
            has_paint = painted or "fill" in attrs or "stroke" in attrs
            if tag == "stop" and "stop-color" not in attrs or tag not in ("g", "linearGradient", "stop") and not has_paint:
                raise _Problem("a shape with no colour")
            out = ElementTree.Element(tag, attrs)
            out.extend(self.children(child, tag, depth + 1, has_paint))
            yield out


def compile_drawing(data, kind, colours):
    try:
        source = data.decode("utf-8")
        if any(mark in source for mark in ("<!", "<?", "&", "\0")):
            raise _Problem(_BAD_XML)
        root = ElementTree.fromstring(source)
    except (UnicodeError, ElementTree.ParseError) as exc:
        raise _Problem(_BAD_XML) from exc
    result = _canvas(root, kind)
    canvas = ElementTree.Element("svg", xmlns=_NS)
    for attr in ("width", "height", "viewBox", "preserveAspectRatio"):
        if attr in root.attrib:
            canvas.set(attr, root.get(attr))
    canvas.set("fill", "none")
    compiler = _Compiler(kind, colours)
    canvas.extend(compiler.children(root, "svg"))
    if compiler.links - compiler.definitions:
        raise _Problem("a reference to nothing in the drawing")
    result["svg"] = ElementTree.tostring(canvas, encoding="unicode").replace(" />", "/>")
    return result, compiler.used
