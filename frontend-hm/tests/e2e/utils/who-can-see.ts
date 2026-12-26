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

/** "Who can see what" in the server's words. */
export async function answerWho(page: Page, body = answers.who_administrator) {
  await page.route("**/api/who-can-see?*", (route) =>
    route.fulfill({ json: body }),
  );
}
