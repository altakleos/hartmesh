import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const words = {
  "en-US": {
    add: "Add a name",
    change: "Change name",
    field: "Name",
    save: "Save",
    address: "A name can't be an email address.",
  },
  "zh-CN": {
    add: "添加姓名",
    change: "更改姓名",
    field: "姓名",
    save: "保存",
    address: "姓名不能是邮箱地址。",
  },
};
const account = "/workspace/chats/new?settings=account";

/** The signed-in person; the server keeps what they save. */
async function open(page: Page) {
  const sent: (string | null)[] = [];
  mockLangGraphAPI(page, { threads: [] });
  await page.route("**/api/v1/auth/my-links", (route) =>
    route.fulfill({ json: { links: [] } }),
  );
  await page.route("**/api/v1/auth/name", async (route) => {
    const { name } = route.request().postDataJSON() as { name: string | null };
    sent.push(name);
    await (name?.includes("@")
      ? route.fulfill({
          status: 422,
          json: { detail: { code: "not_understood" } },
        })
      : route.fulfill({ json: { name } }));
  });
  await page.goto(account);
  return sent;
}

for (const locale of ["en-US", "zh-CN"] as const) {
  const copy = words[locale];
  test(
    `a person names themselves by keyboard, also with large letters (${locale})`,
    { tag: "@phone" },
    async ({ page, context, baseURL }, testInfo) => {
      test.slow();
      await context.addCookies([
        { name: "locale", value: locale, url: baseURL! },
      ]);
      const pictures = process.env.OWN_NAME_PICTURES;
      const picture = async (name: string) => {
        if (pictures)
          await page.screenshot({
            path: `${pictures}/${name}-${locale}-${testInfo.project.name}.png`,
            animations: "disabled",
          });
      };
      for (const [size, width, height, zoom] of [
        ["narrow-200", 320, 720, 2],
        ["phone", 360, 720, 1],
        ["tablet", 768, 1024, 1],
        ["desk", 1280, 800, 1],
      ] as const) {
        await page.setViewportSize({ width, height });
        const sent = await open(page);
        await page.addStyleTag({
          content: `html { font-size: ${zoom * 100}% }`,
        });
        const settings = page.getByRole("dialog").first();
        const add = settings.getByRole("button", { name: copy.add });
        await expect(add).toBeVisible({ timeout: 15_000 });
        await picture(`account-${size}`);

        await add.focus();
        await page.keyboard.press("Enter");
        const window = page.getByRole("dialog", { name: copy.add });
        const field = window.getByRole("textbox", { name: copy.field });
        await expect(field).toBeFocused();
        await page.keyboard.type("toni@example.com");
        await page.keyboard.press("Enter");
        await expect(window.getByRole("alert")).toHaveText(copy.address);
        await expect(field).toBeFocused();
        await page.keyboard.press("ControlOrMeta+a");
        await page.keyboard.type("Toni Example");
        await picture(`46-name-${size}`);
        expect(
          await window.evaluate(
            (element) => element.scrollWidth - element.clientWidth,
          ),
        ).toBeLessThanOrEqual(0);
        await page.keyboard.press("Enter");

        await expect(window).toHaveCount(0);
        const change = settings.getByRole("button", { name: copy.change });
        await expect(change).toBeFocused();
        await expect(
          settings.getByRole("region").getByText("Toni Example").first(),
        ).toBeVisible();
        // The row of Settings stands beside the section on a wide screen only.
        if (width >= 1280)
          await expect(page.locator("#settings-value-account")).toHaveText(
            "Toni Example",
          );
        expect(sent).toEqual(["toni@example.com", "Toni Example"]);
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth,
          ),
        ).toBeLessThanOrEqual(0);
        await picture(`account-named-${size}`);
        // The sidebar's account button behind Settings is drawn from the same state.
        if (width >= 1280) {
          await page.keyboard.press("Escape");
          await expect(settings).toHaveCount(0);
          await expect(
            page.getByRole("button", { name: /Toni Example/ }),
          ).toBeVisible();
          await picture(`menu-named-${size}`);
        }
      }
    },
  );
}
