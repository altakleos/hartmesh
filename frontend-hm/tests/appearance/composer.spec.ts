import { expect, test } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "../e2e/utils/mock-api";

import { answers, fontPath, sample } from "./renderer";

for (const agent of [undefined, "planner"]) {
  for (const mode of ["light", "dark"] as const) {
    test(`${agent ?? "chat"} lets the ${mode} page show below the composer`, async ({
      page,
      baseURL,
    }) => {
      await page.context().addCookies([
        {
          name: "access_token",
          value: "blocking-screen-session",
          url: baseURL,
        },
      ]);
      mockLangGraphAPI(page, {
        agents: agent ? [{ name: agent }] : [],
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            agent_name: agent,
            title: "Monday meeting",
          },
        ],
      });
      await page.emulateMedia({ colorScheme: mode });
      await page.addInitScript(
        (value) => localStorage.setItem("theme", value),
        mode,
      );
      await page.route("**/api/v1/auth/preferences", (route) =>
        route.fulfill({
          json: { theme_id: sample.id, first_reply_completed: true },
        }),
      );
      await page.route("**/api/v1/themes**", (route) => {
        const path = new URL(route.request().url()).pathname;
        return path.includes("/fonts/")
          ? route.fulfill({ path: fontPath })
          : route.fulfill({ json: answers[path] });
      });
      const prefix = agent ? "/workspace/agents/" + agent : "/workspace";
      await page.goto(prefix + "/chats/" + MOCK_THREAD_ID);
      await expect(page.locator("html")).toHaveAttribute(
        "data-paint-pattern",
        "",
      );
      await expect(
        page.getByText("Response in thread Monday meeting"),
      ).toBeVisible();
      const composer = page.locator('[data-theme-part="composer"]');
      await expect(composer).toBeVisible();
      const clip = await composer.evaluate(async (form) => {
        await document.fonts.ready;
        let previous = "";
        for (let frames = 0; frames < 15; ) {
          await new Promise(requestAnimationFrame);
          const rect = JSON.stringify(form.getBoundingClientRect());
          frames = rect === previous ? frames + 1 : 0;
          previous = rect;
        }
        const box = form.getBoundingClientRect();
        return {
          x: Math.ceil(box.left),
          y: innerHeight - 4,
          width: Math.floor(box.width),
          height: 4,
        };
      });
      const visible = await page.screenshot({ clip });
      // Compare with the page at the same coordinates, keeping layout intact.
      await composer.evaluate((form) => {
        form.parentElement!.style.visibility = "hidden";
      });
      const background = await page.screenshot({ clip });
      expect(visible.equals(background)).toBe(true);
    });
  }
}
