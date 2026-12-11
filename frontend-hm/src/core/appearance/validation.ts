import {
  COLOURS,
  type ThemeCatalogue,
  type ThemeColour,
  type ThemeVersion,
} from "./themes";

function luminance(hex: string) {
  const channels = [1, 3, 5].map(
    (start) => parseInt(hex.slice(start, start + 2), 16) / 255,
  );
  const linearChannels = channels.map((value) =>
    value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
  );
  return (
    0.2126 * linearChannels[0]! +
    0.7152 * linearChannels[1]! +
    0.0722 * linearChannels[2]!
  );
}

const surfaces = ["page", "surface", "sunken", "bubble"] as const;
const checks: [ThemeColour, readonly ThemeColour[], number][] = [
  ["text", [...surfaces, "action-soft", "ok-bg", "warn-bg", "bad-bg"], 4.5],
  ["quiet-text", surfaces, 4.5],
  ["placeholder", ["surface", "page"], 4.5],
  ["action", ["page", "surface", "sunken", "action-soft"], 4.5],
  ["on-action", ["action"], 4.5],
  ["ok", ["ok-bg", "surface", "page"], 4.5],
  ["warn", ["warn-bg", "surface", "page"], 4.5],
  ["bad", ["bad-bg", "surface", "page"], 4.5],
  ["control", ["surface", "page", "sunken"], 3],
];

const validId = /^[A-Za-z0-9_.-]{1,64}$/;
const validColour = /^#[0-9a-f]{6}$/i;

function hasNames(name: { "en-US": string; "zh-CN": string }) {
  return [name?.["en-US"], name?.["zh-CN"]].every(
    (value) => typeof value === "string" && value.trim().length > 0,
  );
}

function checkVersion(
  version: ThemeVersion | undefined,
  label: string,
  errors: string[],
) {
  if (version?.ground !== "light" && version?.ground !== "dark") {
    errors.push(`${label}: expected a light or dark ground`);
  }
  const values = new Map<ThemeColour, number>();
  for (const name of COLOURS) {
    const value = version?.colours?.[name];
    if (typeof value !== "string" || !validColour.test(value)) {
      errors.push(`${label}: ${name} must be a six-digit RGB colour`);
    } else {
      values.set(name, luminance(value));
    }
  }
  for (const [foreground, backgrounds, minimum] of checks) {
    for (const background of backgrounds) {
      const fg = values.get(foreground);
      const bg = values.get(background);
      if (fg === undefined || bg === undefined) continue;
      const ratio = (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);
      if (ratio < minimum) {
        errors.push(
          `${label}: ${foreground} on ${background} is ${ratio.toFixed(2)}:1, needs ${minimum}:1`,
        );
      }
    }
  }
}

export function checkThemeCatalogue(catalogue: ThemeCatalogue) {
  const errors: string[] = [];
  const categories = new Set<string>();
  for (const category of catalogue.categories) {
    if (
      typeof category.id !== "string" ||
      !validId.test(category.id) ||
      categories.has(category.id)
    ) {
      errors.push(`Category ${category.id}: invalid or duplicate id`);
    }
    if (!hasNames(category.name))
      errors.push(`Category ${category.id}: missing localized name`);
    categories.add(category.id);
  }
  const ids = new Set<string>();
  for (const theme of catalogue.themes) {
    const label = `Theme ${theme.id}`;
    if (
      typeof theme.id !== "string" ||
      !validId.test(theme.id) ||
      ids.has(theme.id)
    )
      errors.push(`${label}: invalid or duplicate id`);
    if (!categories.has(theme.category))
      errors.push(`${label}: unknown category ${theme.category}`);
    if (!hasNames(theme.name)) errors.push(`${label}: missing localized name`);
    ids.add(theme.id);
    for (const choice of ["light", "dark"] as const) {
      checkVersion(theme.versions?.[choice], `${label}, ${choice}`, errors);
    }
  }
  const defaults = catalogue.themes.filter((theme) => theme.default === true);
  if (defaults.length !== 1) {
    errors.push(
      `Expected one default theme, found ${defaults.length}: ${defaults.map(({ id }) => id).join(", ")}`,
    );
  }
  return errors;
}
