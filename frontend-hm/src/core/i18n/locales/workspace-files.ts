import type { Locale } from "../locale";

import { localeWords } from "./chinese-words";
import { workspaceFilesEnUS } from "./en-US";

export { workspaceFilesEnUS } from "./en-US";

export function workspaceFilesTranslations(locale: Locale) {
  return localeWords(locale, "workspaceFiles", workspaceFilesEnUS);
}
