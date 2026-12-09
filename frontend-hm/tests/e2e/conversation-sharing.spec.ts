import { expect, test, type Page, type Route } from "@playwright/test";

import { draftCard, prepareDrafts } from "./utils/draft-results-fixture";
import {
  prepareReport,
  REPORT_THREAD,
  reportDialog,
  reportPane,
} from "./utils/report-result";

const tag = "@phone";
const sharingLine = (page: Page) =>
  page.getByText("Shared with everyone: PDF, Excel", { exact: true });
const visitNotice = (page: Page) =>
  reportPane(page).getByText(/Shared with everyone at the company:/);

async function sharePdfAndExcel(page: Page) {
  await draftCard(page, 2).click();
  const sheet = await reportDialog(page, "Share with everyone…");
  await sheet.getByRole("checkbox", { name: /Editable Word report/ }).uncheck();
  await sheet.getByRole("button", { name: "Share 2 files" }).click();
  await expect(visitNotice(page)).toBeVisible();
  await page
    .getByRole("button", { name: "Back to the conversation", exact: true })
    .click();
  await expect(sharingLine(page)).toBeVisible();
}

test(
  "a report restores confirmed format shares and can stop them after a reload",
  { tag },
  async ({ page }) => {
    await prepareDrafts(page);
    await sharePdfAndExcel(page);
    await page.reload();
    await expect(sharingLine(page)).toBeVisible();
    await draftCard(page, 2).click();
    await expect(visitNotice(page)).toHaveCount(0);
    const more = await reportDialog(page, "More");
    await more
      .getByRole("button", {
        name: /Stop sharing with everyone.*Shared: PDF, Excel/,
      })
      .click();
    await page
      .getByRole("button", { name: "Back to the conversation", exact: true })
      .click();
    await expect(sharingLine(page)).toHaveCount(0);
    await page.reload();
    await expect(draftCard(page, 2)).toBeVisible();
    await expect(sharingLine(page)).toHaveCount(0);
  },
);

test(
  "a returned file restores its sharing sign and guarded stop action",
  { tag },
  async ({ page }) => {
    await page.route("**/api/plugins", (route) => route.fulfill({ json: [] }));
    await prepareReport(page, { ordinary: true, count: 1 });
    let shared:
      | { path: string; publication: Record<string, unknown> }
      | undefined;
    const id = "9ab7b204-8458-4774-a008-71c68043ea9d";
    await page.route(`**/api/threads/${REPORT_THREAD}/shared-files`, (route) =>
      route.fulfill({ json: { files: shared ? [shared] : [] } }),
    );
    await page.route("**/api/shared/publish", (route) => {
      const posted = route.request().postDataJSON() as { path: string };
      const publication = {
        name: "dispatch.pdf",
        path: "dispatch.pdf",
        can_remove: true,
        revision: "a".repeat(64),
        publication_id: id,
        published_at: "2026-09-10T11:00:00Z",
      };
      shared = { path: posted.path, publication };
      return route.fulfill({ status: 201, json: publication });
    });
    await page.route("**/api/file-browser/v1/shared/remove", (route) => {
      const command = route.request().postDataJSON() as {
        expected_publication_id: string;
      };
      expect(command.expected_publication_id).toBe(id);
      shared = undefined;
      return route.fulfill({ status: 204 });
    });
    const open = page.getByRole("button", { name: /Open dispatch.pdf/ });
    const more = () =>
      page
        .getByTestId("returned-file-actions")
        .getByRole("button", { name: /More/ });
    const action = (text: RegExp) =>
      page.getByRole("dialog").getByRole("button", { name: text });
    const stop = /^Stop sharing with everyone/;
    await open.click();
    await more().click();
    await action(/^Share with everyone/).click();
    await page
      .getByRole("button", { name: "Back to the conversation", exact: true })
      .click();
    await page.reload();
    await expect(open).toContainText("Shared with everyone");
    await open.click();
    await expect(
      reportPane(page).getByRole("button", { name: "Undo", exact: true }),
    ).toHaveCount(0);
    await more().click();
    await action(stop).click();
    await page
      .getByRole("button", { name: "Back to the conversation", exact: true })
      .click();
    await page.reload();
    await expect(open).toBeVisible();
    await expect(open).not.toContainText("Shared with everyone");
    await open.click();
    await more().click();
    await expect(action(stop)).toHaveCount(0);
  },
);

test(
  "a pending receipt shows no sign and a failed read keeps shares confirmed during this visit",
  { tag },
  async ({ page }) => {
    let pending = false;
    let reject = false;
    let resume = () => undefined as void;
    const held = new Promise<void>((resolve) => {
      resume = resolve;
    });
    let holdObserved = () => undefined as void;
    const observed = new Promise<void>((resolve) => {
      holdObserved = resolve;
    });
    const sharedResponse = async (route: Route, files: unknown[]) => {
      if (pending) {
        holdObserved();
        await held;
      }
      if (reject)
        await route.fulfill({
          status: 503,
          json: { detail: "Temporarily unavailable" },
        });
      else await route.fulfill({ json: { files } });
    };
    await prepareDrafts(page, { sharedResponse });
    await sharePdfAndExcel(page);
    pending = true;
    await page.reload();
    await observed;
    const card = draftCard(page, 2);
    await expect(card).toBeVisible();
    await expect(sharingLine(page)).toHaveCount(0);
    const before = await card.boundingBox();
    pending = false;
    resume();
    await expect(sharingLine(page)).toBeVisible();
    const after = await card.boundingBox();
    expect([after?.width, after?.height, after?.x]).toEqual([
      before?.width,
      before?.height,
      before?.x,
    ]);

    await card.click();
    const more = await reportDialog(page, "More");
    await more
      .getByRole("button", { name: /^Stop sharing with everyone/ })
      .click();
    await expect(visitNotice(page)).toHaveCount(0);
    await expect
      .poll(async () => {
        const menu = await reportDialog(page, "More");
        const available = await menu
          .getByRole("button", { name: /^Share with everyone…/ })
          .isVisible();
        await page.keyboard.press("Escape");
        return available;
      })
      .toBe(true);
    await page
      .getByRole("button", { name: "Back to the conversation", exact: true })
      .click();
    reject = true;
    await sharePdfAndExcel(page);
    await expect(sharingLine(page)).toBeVisible();
  },
);
