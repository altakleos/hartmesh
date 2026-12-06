import { APP_VERSION } from "@/version";

/**
 * The built-in About text shows the product name and version.
 */
export function aboutMarkdown(
  name: string,
  version: string = APP_VERSION,
): string {
  return `# ${escapeMarkdown(name)}\n\nWorkspace version ${version}.\n`;
}

/** The name as typed: a `#`, `*`, `_` or `[` in it is part of the name, not markup. */
function escapeMarkdown(text: string): string {
  return text.replace(/[\\`*_[\]#<>|~]/g, "\\$&");
}
