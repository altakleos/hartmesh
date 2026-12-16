import { readFileSync } from "node:fs";

import type { Page } from "@playwright/test";

import type { Catalogue } from "../../src/core/appearance/installed";
import type { AppearanceRecord } from "../../src/core/appearance/paint";

const endpoint = "/api/v1/themes";
const answers = JSON.parse(
  readFileSync("../backend/tests/fixtures/theme_responses.json", "utf8"),
) as Record<string, AppearanceRecord>;

// Repeat the examples to exercise scrolling and long translated labels.
const groups = [
  ["everyday", "Everyday", "sample-plain", 13],
  ["contrast", "High contrast", "sample-contrast", 13],
  ["night", "Night", "sample-night", 1],
] as const;
export const records: AppearanceRecord[] = groups.flatMap(
  ([category, , id, count]) => {
    const example = answers[endpoint + "/" + id]!;
    return Array.from({ length: count }, (_, i) => {
      const suffix =
        i === 0
          ? ""
          : i === 11
            ? " with a long label that wraps onto the next line"
            : " " + i;
      return {
        ...example,
        category,
        id: i === 0 ? id : id + "-" + i,
        name: { en: example.name.en + suffix, zh: example.name.zh + suffix },
      };
    });
  },
);
export const menu: Catalogue = {
  default: "sample-plain",
  categories: groups.map(([id, en]) => ({
    id,
    name: { en, zh: en },
    themes: records
      .filter((r) => r.category === id)
      .map((r) => ({
        id: r.id,
        name: r.name,
        versions: r.versions.light ? ["light", "dark"] : ["dark"],
      })),
  })),
};
export async function sessionCookie(page: Page) {
  const url = "http://127.0.0.1:" + (process.env.E2E_FRONTEND_PORT ?? "3920");
  await page
    .context()
    .addCookies([{ name: "access_token", value: "test-appearance", url }]);
}
export async function themeRoutes(page: Page) {
  await sessionCookie(page);
  await page.route("**/api/v1/auth/preferences", (r) =>
    r.fulfill({ json: { theme_id: null, first_reply_completed: true } }),
  );
  return page.route("**/api/v1/themes**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === endpoint) return route.fulfill({ json: menu });
    const id = path.split("/").pop();
    const record = records.find(
      (r) => r.id === (id === "default" ? menu.default : id),
    );
    return record
      ? route.fulfill({ json: record })
      : route.fulfill({ status: 404 });
  });
}
