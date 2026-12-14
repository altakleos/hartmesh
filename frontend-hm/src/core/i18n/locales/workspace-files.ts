import type { Locale } from "../locale";

import { workspaceFilesEnUS } from "./en-US";
import { workspaceFilesZhCN } from "./zh-CN";

export { workspaceFilesEnUS } from "./en-US";

export function workspaceFilesTranslations(locale: Locale) {
  return locale === "zh-CN" ? workspaceFilesZhCN : workspaceFilesEnUS;
}
