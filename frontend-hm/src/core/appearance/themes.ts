import data from "@/core/appearance/theme-catalogue-data";
import type { Locale } from "@/core/i18n/locale";

export const COLOURS = [
  "page",
  "surface",
  "sunken",
  "bubble",
  "text",
  "quiet-text",
  "placeholder",
  "line",
  "control",
  "action",
  "on-action",
  "action-soft",
  "ok",
  "ok-bg",
  "warn",
  "warn-bg",
  "bad",
  "bad-bg",
] as const;

export type ThemeColour = (typeof COLOURS)[number];
export type ThemeGround = "light" | "dark";
export type AppearanceChoice = ThemeGround | "system";
export type ThemeVersion = {
  ground: ThemeGround;
  colours: Record<ThemeColour, string>;
};
type LocalizedName = Record<Locale, string>;
export type NamedTheme = {
  id: string;
  name: LocalizedName;
  category: string;
  default?: boolean;
  versions: Record<ThemeGround, ThemeVersion>;
};
export type ThemeCatalogue = {
  categories: { id: string; name: LocalizedName }[];
  themes: NamedTheme[];
};

export const themeCatalogue = data as ThemeCatalogue;
export const THEME_STORAGE_KEY = "appearance-theme";

export function defaultTheme(catalogue: ThemeCatalogue) {
  return catalogue.themes.find((theme) => theme.default)!;
}

export function findTheme(
  catalogue: ThemeCatalogue,
  id: string | null | undefined,
) {
  return (
    catalogue.themes.find((theme) => theme.id === id) ?? defaultTheme(catalogue)
  );
}
