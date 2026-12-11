import {
  COLOURS,
  THEME_STORAGE_KEY,
  type ThemeCatalogue,
  type ThemeGround,
} from "./themes";

// This function is also called by the inline script before hydration. Keep its
// inputs explicit so the script needs no imported values.
export function applyAppearance(
  root: HTMLElement,
  keys: readonly string[],
  catalogue: ThemeCatalogue,
  id: string | null,
  choice: ThemeGround,
) {
  const theme =
    catalogue.themes.find((item) => item.id === id) ??
    catalogue.themes.find((item) => item.default);
  if (!theme) return;
  const palette = theme.versions[choice];
  root.classList.toggle("dark", palette.ground === "dark");
  root.classList.toggle("light", palette.ground === "light");
  root.style.colorScheme = palette.ground;
  root.toggleAttribute("data-named-appearance", !theme.default);
  for (const key of keys) {
    const property = "--" + key;
    if (theme.default) root.style.removeProperty(property);
    else
      root.style.setProperty(
        property,
        palette.colours[key as keyof typeof palette.colours],
      );
  }
}

export function initialAppearanceScript(
  catalogue: ThemeCatalogue,
  storageKey: string,
) {
  const data = JSON.stringify([
    COLOURS,
    catalogue,
    THEME_STORAGE_KEY,
    storageKey,
  ]).replaceAll("<", "\\u003c");
  return `(${function (
    apply: typeof applyAppearance,
    args: [readonly string[], ThemeCatalogue, string, string],
  ) {
    const [keys, catalogue, themeKey, choiceKey] = args;
    let id: string | null = null;
    let choice: string | null = null;
    try {
      id = localStorage.getItem(themeKey);
      choice = localStorage.getItem(choiceKey);
    } catch {
      // The default remains available when storage is blocked.
    }
    const isDark =
      location.pathname === "/" ||
      choice === "dark" ||
      (choice === "system" &&
        matchMedia("(prefers-color-scheme: dark)").matches);
    apply(
      document.documentElement,
      keys,
      catalogue,
      id,
      isDark ? "dark" : "light",
    );
  }.toString()})(${applyAppearance.toString()},${data})`;
}
