import { expect, test, type Page } from "@playwright/test";

import type { ServiceView } from "../../src/core/connections/types";
import { adminService } from "../fixtures/connection-rows";

import { connections, CONNECTIONS, listPage } from "./utils/connections";

const off = (id: string, changes: Partial<ServiceView> = {}) =>
  adminService(id, 0, { status: "off", company: null, ...changes });

async function open(page: Page, services: ServiceView[]) {
  const state = await connections(page, services, { firstPage: true });
  state.onChange = async (route) => {
    if (!route.request().url().includes("/sign-in")) return false;
    await route.fulfill({ status: 503, json: { detail: "Not now" } });
    return true;
  };
  await page.goto(CONNECTIONS);
  await page.getByRole("button", { name: "Company connections" }).click();
  return state;
}

const connect = (page: Page, name: string) =>
  listPage(page)
    .getByRole("listitem")
    .filter({ hasText: name })
    .getByRole("button")
    .first()
    .click();

test(
  "one press connects a service that is off and asks to switch it on",
  { tag: "@phone" },
  async ({ page }) => {
    const state = await open(page, [off("sample-mail")]);
    await connect(page, "Sample Mail");
    const question = page.getByRole("dialog", {
      name: "Connect Sample Mail for the company?",
    });
    await expect(question).toContainText("This also switches Sample Mail on");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      ),
    ).toBeLessThanOrEqual(0);
    await question.getByRole("button", { name: /^Continue/ }).click();
    await expect
      .poll(() => state.calls[0]?.body)
      .toMatchObject({ scope: "company", switch_on: true });
  },
);

test("a key for a service that is off asks the same", async ({ page }) => {
  await open(page, [off("sample-pay")]);
  await connect(page, "Sample Pay");
  const question = page.getByRole("dialog");
  for (const field of await question.locator("input").all())
    await field.fill("made-up");
  const sent = page.waitForRequest((request) => request.method() === "PUT");
  await question.getByRole("button", { name: "Save and check" }).click();
  expect((await sent).url()).toMatch(/\/sample-pay\/key\?switch_on=true$/);
});

test(
  "a service without its set-up leads to the steps",
  { tag: "@phone" },
  async ({ page }) => {
    const row = off("sample-mail");
    await open(page, [
      { ...row, setup: { ...row.setup!, client: "provided", state: "needed" } },
    ]);
    await connect(page, "Sample Mail");
    await expect(page.getByRole("button", { name: /^Set up/ })).toBeFocused();
  },
);

for (const height of [640, 740])
  test(
    `the line is read before Continue can be pressed, 360 by ${height}`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 360, height });
      await open(page, [off("sample-mail", { unverified: true })]);
      await connect(page, "Sample Mail");
      const question = page.getByRole("dialog", {
        name: "Connect Sample Mail for the company?",
      });
      await expect(
        question.getByRole("button", { name: /^Continue/ }),
      ).toBeInViewport();
      await expect(
        question.getByText("This also switches Sample Mail on"),
      ).toBeInViewport({ ratio: 1 });
      await expect(question.getByText("Not tested yet")).toBeInViewport();
    },
  );

for (const [zh, height] of [
  [false, 640],
  [false, 740],
  [true, 640],
  [true, 740],
] as const)
  test(
    `a service changed under the question is said in view, 360 by ${height}, Chinese ${zh}`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 360, height });
      const state = await connections(page, [off("sample-mail")], {
        firstPage: true,
        zh,
      });
      state.onChange = async (route) => {
        await route.fulfill({ status: 503, json: { detail: "Not now" } });
        return true;
      };
      await page.goto(CONNECTIONS);
      await page
        .getByRole("button", { name: zh ? "公司连接" : "Company connections" })
        .click();
      await connect(page, "Sample Mail");
      const question = page.getByRole("dialog").last();
      const confirm = question.getByRole("button", {
        name: zh ? /^前往/ : /^Continue/,
      });
      await expect(confirm).toBeInViewport();
      // A colleague switches it on; the list is read again.
      state.view.services[0]!.status = "on";
      const read = page.waitForResponse("**/api/connections");
      await page.evaluate(() =>
        window.dispatchEvent(new Event("visibilitychange")),
      );
      await read;
      await page.waitForTimeout(200);
      await confirm.click();
      const said = question.getByRole("alert");
      await expect(said).toBeInViewport({ ratio: 1 });
      await expect(said).toBeFocused();
      expect(state.calls).toEqual([]);
      await confirm.click();
      await expect.poll(() => state.calls.length).toBe(1);
      expect(state.calls[0]!.body).not.toHaveProperty("switch_on");
    },
  );
