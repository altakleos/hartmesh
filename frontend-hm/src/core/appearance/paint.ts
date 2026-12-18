import type { ThemeGround, ThemeVersion } from "./themes";

type Face = {
  like: "sans" | "mono" | "serif";
  files: { font: string; weight: number; italic: boolean }[];
};

type ImageTile = { svg: string; width: number | "100%"; height: number };
type Surface = Pick<ThemeVersion, "colours"> & {
  bar?: Record<"ground" | "raised" | "text" | "quiet" | "line", string>;
  "double-line"?: string;
  wash?: string;
  clouds?: boolean;
  glow?: boolean;
  pattern?: ImageTile;
  outline?: ImageTile & { covers: "foot" | "all" };
  edge?: ImageTile;
  picture?: { svg: string };
};

export type AppearanceRecord = {
  id: string;
  category: string;
  name: { en: string; zh: string };
  layers: {
    shape: "crisp" | "soft" | "round";
    cards: string;
    "bar-line"?: "none" | "plain";
    corners?: string;
    message: string;
    "card-line"?: "control" | "action" | "text";
    "line-width"?: 1 | 1.5 | 2;
    icons?: { weight: number; ends: "butt" | "square" | "round" };
    answer?: "plain" | "card";
    contrast?: "high";
  };
  type: {
    heading?: string;
    names?: string;
    text?: string;
    title?: string;
    "heading-weight"?: number;
    "heading-spacing"?: number;
    "title-size"?: number;
    "heading-capitals"?: boolean;
    "label-capitals"?: boolean;
  };
  faces: Record<string, Face>;
  versions: {
    dark: Surface;
    light?: Surface;
  };
};

// Also callable before hydration. All runtime constants belong inside this
// function. Only the fixed switches below can select rules in appearance.css.
export function paintTheme(
  root: HTMLElement,
  record: AppearanceRecord | null,
  mode: ThemeGround,
  signedIn = false,
  fontsOnly = false,
) {
  const style = root.style;
  const fonts = root.ownerDocument.fonts;
  const prefix = "HMDisplay";
  const colours =
    "page surface sunken bubble text quiet-text placeholder line control action on-action action-soft ok ok-bg warn warn-bg bad bad-bg".split(
      " ",
    );
  const set = (key: string, value: string | number) =>
    style.setProperty("--" + key, String(value));
  const old = Array.from(fonts).filter((f) => f.family.startsWith(prefix));
  const keep = new Set<FontFace>();
  if (!fontsOnly) {
    for (const p of Array.from(style)) {
      if (
        p.startsWith("--paint-") ||
        p.startsWith("--part-") ||
        colours.includes(p.slice(2))
      )
        style.removeProperty(p);
    }
    for (const attr of root.getAttributeNames())
      if (attr.startsWith("data-paint-")) root.removeAttribute(attr);
    const dark = mode === "dark" || (!!record && !record.versions.light);
    root.classList.toggle("light", !dark);
    root.classList.toggle("dark", dark);
    style.colorScheme = dark ? "dark" : "light";
    root.toggleAttribute("data-named-appearance", !!record);
    const surface =
      record && (dark ? record.versions.dark : record.versions.light);
    const isDark = (colour?: string) => {
      if (!colour) return dark;
      const channel = (offset: number) => {
        const c = parseInt(colour.slice(offset, offset + 2), 16) / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      };
      return (
        0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5) <= 0.18
      );
    };
    root.toggleAttribute(
      "data-paint-dark-panel",
      isDark(surface?.bar?.ground ?? surface?.colours.sunken),
    );
    root.toggleAttribute("data-paint-dark-page", isDark(surface?.colours.page));
    if (!record) {
      old.forEach((f) => fonts.delete(f));
      return;
    }
    const v = dark ? record.versions.dark : record.versions.light!;
    const l = record.layers;
    const c = v.colours;
    for (const key of colours) {
      const value = c[key as keyof typeof c];
      if (/^#[0-9a-f]{6}$/i.test(value)) set(key, value);
    }
    const flag = (name: string, on = true) => {
      if (on) root.toggleAttribute("data-paint-" + name, true);
    };
    flag("active");
    flag("glass-bar", l.cards === "glass" && !v.bar);
    flag("bar", !!v.bar);
    flag("glow", !!v.glow);
    flag("clouds", !!v.clouds);
    flag("pattern", !!v.pattern);
    flag("picture", !!v.picture);
    flag("repeat", v.outline?.covers === "all");
    const bare = !!v.edge || l["bar-line"] === "none";
    flag("bare", bare);
    flag("double", !!v["double-line"] && !bare);
    flag("edge", !!v.edge);
    if (v.bar)
      for (const key of [
        "ground",
        "raised",
        "text",
        "quiet",
        "line",
      ] as const) {
        const ink = v.bar[key];
        if (/^#[0-9a-f]{6}$/i.test(ink)) set("paint-bar-" + key, ink);
      }
    for (const key of ["wash", "double-line"] as const) {
      const ink = v[key];
      if (ink && /^#[0-9a-f]{6}$/i.test(ink)) set("paint-" + key, ink);
    }
    for (const key of ["pattern", "outline", "edge", "picture"] as const) {
      const image = v[key];
      if (!image) continue;
      set(
        "paint-" + key,
        'url("data:image/svg+xml,' + encodeURIComponent(image.svg) + '")',
      );
      if ("width" in image) {
        set(
          "paint-" + key + "-width",
          image.width === "100%" ? "100%" : Number(image.width) + "px",
        );
        set("paint-" + key + "-height", Number(image.height) + "px");
      }
    }
    flag("high", l.contrast === "high");
    flag("answer", l.answer === "card");
    for (const kind of "fill shadow cushion lift hard raised double dash stitch glass rule inset bevel neon stack frame band gloss tab plate".split(
      " ",
    ))
      flag("card-" + kind, kind === l.cards);
    for (const kind of "solid gloss outline rule prompt glass note stamp neon bevel double tape ticket caption shade".split(
      " ",
    ))
      flag("message-" + kind, kind === l.message);

    const [button, card, composer, sheet, message, tail, tile] =
      l.shape === "round"
        ? ([22, 20, 24, 24, 22, 8, 12] as const)
        : l.shape === "crisp"
          ? ([2, 3, 4, 4, 4, 0, 2] as const)
          : ([8, 12, 18, 16, 16, 4, 8] as const);
    const corners: Record<string, number[]> = {
      square: [0],
      big: [26],
      drop: [20, 20, 20, 4],
      petal: [22, 6, 22, 6],
      leaf: [18, 6, 18, 6],
      slant: [0, 14, 0, 14],
      tabs: [14, 14, 0, 0],
      arch: [22, 22, 4, 4],
    };
    for (const [name, radius] of Object.entries({
      button,
      field: Math.min(12, button),
      title: Math.min(8, button),
      card,
      composer,
      sheet,
      message,
      tail,
      tile,
    }))
      set("part-" + name + "-radius", radius + "px");
    if (l.corners && Object.hasOwn(corners, l.corners))
      set("paint-corners", corners[l.corners]!.map((x) => x + "px").join(" "));
    set("paint-width", Number(l["line-width"] ?? 1) + "px");
    set(
      "paint-line",
      l["card-line"] === "action"
        ? "var(--action)"
        : l["card-line"] === "text"
          ? "var(--text)"
          : "var(--control)",
    );
    if (l.icons) {
      const ends = l.icons.ends;
      flag("icons");
      set("paint-weight", Number(l.icons.weight));
      set(
        "paint-cap",
        ends === "square" ? "square" : ends === "butt" ? "butt" : "round",
      );
      set("paint-join", ends === "round" ? "round" : "miter");
    }
    const brightness = (hex: string) =>
      [0.2126, 0.7152, 0.0722].reduce((sum, k, i) => {
        const value = parseInt(hex.slice(1 + i * 2, 3 + i * 2), 16) / 255;
        return (
          sum +
          k *
            (value <= 0.04045
              ? value / 12.92
              : ((value + 0.055) / 1.055) ** 2.4)
        );
      }, 0);
    set(
      "paint-gloss",
      brightness(c["on-action"]) < brightness(c.action) ? "white" : "black",
    );

    const type = record.type;
    set("paint-title-size", Number(type["title-size"] ?? 1));
    set("paint-heading-weight", Number(type["heading-weight"] ?? 600));
    set("paint-spacing", Number(type["heading-spacing"] ?? 0) + "em");
    flag("upper", !!type["heading-capitals"]);
    flag("labels", !!type["label-capitals"]);
  }
  if (!record) return;
  const type = record.type;
  const added = new Set<string>();
  const family = (id?: string) => {
    const face =
      id && Object.hasOwn(record.faces, id) ? record.faces[id] : null;
    if (!face) return "var(--font-sans)";
    const fallback =
      face.like === "mono"
        ? "var(--font-mono, ui-monospace, monospace)"
        : face.like === "serif"
          ? 'ui-serif, Georgia, "Times New Roman", serif'
          : "var(--font-sans)";
    if (!signedIn) return fallback;
    // Registering a URL does not fetch the font. The browser selects a file
    // when text actually uses its family, weight and style.
    const index = Object.keys(record.faces).indexOf(id!);
    const name = prefix + index;
    for (const file of face.files) {
      const key = name + file.font + file.weight + file.italic;
      if (added.has(key)) continue;
      added.add(key);
      if (!/^[0-9a-f]{32}$/.test(file.font)) continue;
      const address = "/api/v1/themes/fonts/" + file.font + ".woff2";
      const font = new FontFace(
        name,
        'url("' + address + '") format("woff2")',
        {
          display: "swap",
          weight: String(Number(file.weight)),
          style: file.italic ? "italic" : "normal",
        },
      );
      keep.add(font);
    }
    return name + ", " + fallback;
  };
  const text = family(type.text);
  const heading = type.heading ? family(type.heading) : text;
  set("paint-text", text);
  set("paint-heading", heading);
  set("paint-names", type.names ? family(type.names) : text);
  set("paint-title", type.title ? family(type.title) : heading);
  old.forEach((f) => fonts.delete(f));
  keep.forEach((f) => fonts.add(f));
}
