import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import type { Page } from "@playwright/test";

/** What a real server answered; the backend's tests write and compare it. */
export const answers = JSON.parse(
  readFileSync(
    resolve(process.cwd(), "../contracts/where_text_goes_answers.v1.json"),
    "utf-8",
  ),
);

/** "Who can see what" in the server's words; *told* gives them for a language. */
export async function answerWho(
  page: Page,
  told: (language: string | null) => object = () => answers.who_administrator,
) {
  await page.route("**/api/who-can-see?*", (route) => {
    const { searchParams } = new URL(route.request().url());
    return route.fulfill({ json: told(searchParams.get("language")) });
  });
}
