import type { AppearanceRecord } from "./paint";

// This check also runs before React starts. Use only local bindings.
export function validRecord(input: unknown): input is AppearanceRecord {
  const object = (v: unknown) =>
    !!v && typeof v === "object" && !Array.isArray(v);
  const id = (v: unknown) =>
    typeof v === "string" &&
    /^[a-z0-9][a-z0-9-]{0,39}$/.test(v) &&
    v !== "default" &&
    v !== "fonts";
  const label = (v: unknown) =>
    typeof v === "string" &&
    [...v].length <= 60 &&
    /[\p{L}\p{N}]/u.test(v) &&
    !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(v);
  const one = (v: unknown, words: string) =>
    typeof v === "string" && words.split(" ").includes(v);
  const range = (v: unknown, min: number, max: number) =>
    typeof v === "number" && v >= min && v <= max;
  const weight = (v: number) => range(v, 100, 900) && v % 100 === 0;
  const colour = (v: unknown) =>
    typeof v === "string" && /^#[a-f0-9]{6}$/i.test(v);
  const palette = (v: object, keys: string) =>
    object(v) && keys.split(" ").every((k) => colour(v[k as keyof typeof v]));
  // Bound nesting even in unrecognised fields. A valid record ends at
  // the font-file properties. Comparing deep untrusted JSON can overflow.
  function shallow(value: unknown, remaining: number): boolean {
    return (
      (!object(value) && !Array.isArray(value)) ||
      (remaining > 0 &&
        Object.values(value as object).every((v: unknown) =>
          shallow(v, remaining - 1),
        ))
    );
  }
  if (!object(input) || !shallow(input, 5)) return false;
  const r = input as AppearanceRecord;
  const { layers: l, faces, type: t, versions } = r;
  if (
    !id(r.id) ||
    !id(r.category) ||
    !label(r.name?.en) ||
    !label(r.name?.zh) ||
    !object(l) ||
    !object(t) ||
    !object(faces) ||
    !object(versions) ||
    !object(versions.dark)
  )
    return false;
  if (
    !one(l.shape, "soft crisp round") ||
    !one(
      l.cards,
      "outline fill shadow cushion lift hard raised double dash stitch glass rule inset bevel neon stack frame band gloss tab plate",
    ) ||
    !one(
      l.message,
      "tint solid outline rule prompt glass note stamp neon bevel double gloss tape ticket caption shade",
    ) ||
    ("corners" in l &&
      !one(l.corners, "square big drop petal slant leaf tabs arch")) ||
    ("card-line" in l && !one(l["card-line"], "control action text")) ||
    ("line-width" in l && ![1, 1.5, 2].includes(l["line-width"]!)) ||
    ("bar-line" in l && !one(l["bar-line"], "plain none")) ||
    ("contrast" in l && l.contrast !== "high") ||
    ("answer" in l && !one(l.answer, "plain card")) ||
    ("icons" in l &&
      (!range(l.icons?.weight, 1, 2.5) ||
        !one(l.icons?.ends, "round square butt")))
  )
    return false;
  if (Object.keys(faces).length > 2) return false;
  for (const [key, f] of Object.entries(faces)) {
    if (
      !id(key) ||
      key === "product" ||
      !one(f?.like, "sans serif mono") ||
      !Array.isArray(f.files) ||
      !range(f.files.length, 1, 8)
    )
      return false;
    for (const file of f.files) {
      if (
        typeof file?.font !== "string" ||
        !/^[0-9a-f]{32}$/.test(file.font) ||
        !weight(file.weight) ||
        typeof file.italic !== "boolean"
      )
        return false;
    }
  }
  for (const key of ["heading", "names", "text", "title"] as const) {
    const face = t[key];
    if (
      key in t &&
      (!id(face) ||
        !(
          Object.hasOwn(faces, face!) ||
          (key === "title" && face === "product")
        ))
    )
      return false;
  }
  if (
    ("title-size" in t && !range(t["title-size"], 0.8, 1.2)) ||
    ("heading-weight" in t && !weight(t["heading-weight"]!)) ||
    ("heading-spacing" in t && !range(t["heading-spacing"], -0.05, 0.2)) ||
    ("heading-capitals" in t && typeof t["heading-capitals"] !== "boolean") ||
    ("label-capitals" in t && typeof t["label-capitals"] !== "boolean")
  )
    return false;
  for (const v of Object.values(versions)) {
    if (
      !object(v) ||
      !palette(
        v.colours,
        "page surface sunken bubble text quiet-text placeholder line control action on-action action-soft ok ok-bg warn warn-bg bad bad-bg",
      ) ||
      ("bar" in v && !palette(v.bar!, "ground raised text quiet line")) ||
      ("double-line" in v && !colour(v["double-line"])) ||
      ("wash" in v && !colour(v.wash)) ||
      ("clouds" in v && (v.clouds !== true || !v.wash)) ||
      ("glow" in v && v.glow !== true)
    )
      return false;
    for (const key of ["pattern", "outline", "edge", "picture"] as const) {
      if (!(key in v)) continue;
      const drawing = v[key];
      if (
        !drawing ||
        typeof drawing.svg !== "string" ||
        !drawing.svg.startsWith("<svg") ||
        /[\uD800-\uDFFF]/u.test(drawing.svg)
      )
        return false;
      if (key === "picture") {
        if ("width" in drawing || "height" in drawing) return false;
        continue;
      }
      const tile = v[key]!;
      if (
        !range(tile.height, 1, key === "edge" ? 24 : 600) ||
        (!range(tile.width, 1, 600) &&
          !(key === "outline" && tile.width === "100%"))
      )
        return false;
      if (key === "outline" && (!v.bar || !one(v.outline?.covers, "all foot")))
        return false;
    }
  }
  return true;
}
