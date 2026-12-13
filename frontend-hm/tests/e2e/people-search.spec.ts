import { expect, test } from "@playwright/test";

import { agent, setupAgents } from "../e2e-real-backend/utils/compose-agents";

const longName = "Cristina".repeat(25);
const longAddress = "c".repeat(60) + "@example.com";

for (const mode of ["name_or_address", "prefix", "exact"] as const) {
  test(
    `the ${mode} picker fits and stays usable from the keyboard`,
    { tag: "@phone" },
    async ({ page }) => {
      test.setTimeout(90_000);
      const state = await setupAgents(page, {
        instance: agent({ sharing: "shared" }),
        extraSynths: [
          agent({
            id: "b".repeat(32),
            name: "Checklist reviewer",
            sharing: "shared",
          }),
        ],
      });
      state.feature.people_search = mode;
      await page.route("**/api/v1/auth/users?**", (route) => {
        const query = new URL(route.request().url()).searchParams.get("query");
        if (query === null) return route.fallback();
        return route.fulfill({
          json: {
            users:
              query === longAddress || query.startsWith("cr")
                ? [
                    {
                      id: "reader",
                      email: longAddress,
                      name: longName,
                      active: true,
                    },
                  ]
                : [],
          },
        });
      });

      await page.goto("/workspace/synths");
      await page.getByRole("button", { name: "Share several" }).click();
      await page
        .getByRole("checkbox", { name: "Researcher", exact: true })
        .check();
      await page.getByRole("button", { name: "Share", exact: true }).click();

      const field = page.getByRole("combobox", { name: "Add people" });
      const dialog = page.getByRole("dialog", { name: "Share Researcher" });
      const result = dialog.getByRole("option", {
        name: new RegExp(longAddress),
      });
      const statusText =
        mode === "exact" ? /No one at your company/ : /No colleague matches/;
      const exact = mode === "exact";
      const address = exact ? longAddress : "cr";
      await expect(field).toHaveAttribute(
        "inputmode",
        mode === "name_or_address" ? "text" : "email",
      );
      await field.evaluate((element) => element.focus({ preventScroll: true }));

      for (const width of [320, 360, 375, 768, 1280]) {
        await page.setViewportSize({ width, height: width < 768 ? 640 : 800 });
        await field.fill("missing");
        if (exact) await field.press("Enter");
        await expect(
          dialog.getByRole("status").filter({ hasText: statusText }),
        ).toBeVisible();
        await field.fill(address);
        if (exact) await field.press("Enter");
        await expect(result).toBeVisible();
        await expect(result).toContainText(longName);
        await expect(result).toContainText(longAddress);
        expect(
          await dialog.evaluate(
            (modal) =>
              modal.scrollWidth <= modal.clientWidth &&
              document.documentElement.scrollWidth <= innerWidth,
          ),
          `dialog fits at ${width}px`,
        ).toBe(true);
        expect(
          await result.evaluate((option) =>
            Array.from(option.querySelectorAll("span")).every(
              (line) => line.scrollWidth <= line.clientWidth,
            ),
          ),
          `names fit at ${width}px`,
        ).toBe(true);
        await expect(field).toBeFocused();
      }

      await field.press("ArrowUp");
      await expect(result).toHaveAttribute("aria-selected", "true");
      await field.press("ArrowDown");
      await expect(field).toBeFocused();
      await field.press("Enter");
      await expect(
        dialog.getByRole("button", { name: "Share with 1 person" }),
      ).toBeEnabled();
    },
  );
}
