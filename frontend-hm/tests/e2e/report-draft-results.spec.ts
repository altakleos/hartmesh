import { expect, test, type Page } from "@playwright/test";

import {
  draftCard,
  firstDraft,
  prepareDrafts,
  repeatedDraft,
  secondDraft,
  withheldReason,
  withheldTitle,
} from "./utils/draft-results-fixture";
import {
  closeReportPane,
  REPORT_LABELS,
  REPORT_TITLE,
  reportDialog,
  reportPane,
} from "./utils/report-result";

const tag = "@phone";
const older = (page: Page, copy = false) =>
  page.getByRole("button", {
    name: `Open draft 1 of ${REPORT_TITLE}, an earlier ${copy ? "copy" : "draft"}`,
  });
const menuFiles = async (page: Page) => {
  await page.getByTestId("conversation-more").click();
  await page
    .getByRole("button", { name: /Files in this conversation/ })
    .click();
  return page.getByRole("dialog", { name: "Files in this conversation" });
};
const checkLine = "This is draft 1. Draft 2 is the newest.";

test(
  "an earlier draft opens independently and each of its file sheets identifies it",
  { tag },
  async ({ page }) => {
    await prepareDrafts(page);
    const earlier = older(page);
    await expect(earlier).toContainText("Draft 1, an earlier draft");
    await expect(earlier).toContainText("Draft 2 is further down.");
    await expect(draftCard(page, 1)).toHaveCount(0);
    await expect(draftCard(page, 2)).toHaveCount(1);
    await expect(draftCard(page, 2)).toContainText(
      "Report · Draft 2 · PDF, Word, Excel",
    );
    await earlier.click();
    const pane = reportPane(page);
    const reading = pane.getByTestId("artifact-view");
    await expect(reading.locator(":scope > :first-child")).toContainText(
      "This is draft 1. Draft 2 is the newest in this conversation.",
    );

    const download = await reportDialog(page, "Download");
    await expect(download.getByText(checkLine, { exact: true })).toBeVisible();
    const file = page.waitForEvent("download");
    await download.getByRole("button", { name: /PDF report/ }).click();
    const downloaded = await file;
    const stream = await downloaded.createReadStream();
    const pieces: Buffer[] = [];
    for await (const chunk of stream) pieces.push(Buffer.from(chunk));
    expect(Buffer.concat(pieces).toString()).toBe(firstDraft.files[0]);
    if (await download.isVisible()) await page.keyboard.press("Escape");

    const save = await reportDialog(page, "Save to My files");
    await expect(save.getByText(checkLine, { exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    const share = await reportDialog(page, "Share with everyone…");
    await expect(share.getByText(checkLine, { exact: true })).toBeVisible();
    await page.keyboard.press("Escape");

    await pane
      .getByRole("button", { name: "Open draft 2", exact: true })
      .click();
    await expect(
      pane.getByText("Report · Draft 2 · PDF, Word, Excel"),
    ).toBeVisible();
    await expect(pane.getByText(checkLine, { exact: true })).toHaveCount(0);
  },
);

test(
  "the report index keeps earlier drafts in a distinct section",
  { tag },
  async ({ page }) => {
    await prepareDrafts(page);
    await expect(draftCard(page, 2)).toBeAttached();
    const files = await menuFiles(page);
    await expect(files.getByText(REPORT_TITLE, { exact: true })).toHaveCount(1);
    await expect(
      files.getByText("Earlier drafts", { exact: true }),
    ).toBeVisible();
    await expect(files.getByRole("button", { name: /Draft 1/ })).toBeVisible();
  },
);

test(
  "the later presentation wins when a draft number is reused",
  { tag },
  async ({ page }) => {
    await prepareDrafts(page, { drafts: [firstDraft, repeatedDraft] });
    await expect(draftCard(page, 1)).toHaveCount(1);
    const earlier = older(page, true);
    await expect(earlier).toContainText("Made again further down.");
    await earlier.click();
    const pane = reportPane(page);
    await expect(
      pane.getByText(
        "This draft was made again further down in this conversation. The later copy may have more files.",
      ),
    ).toBeVisible();
    await pane.getByRole("button", { name: "Open the later copy" }).click();
    await expect(
      pane.getByText("Report · Draft 1 · PDF, Word, Excel"),
    ).toBeVisible();
    await expect(
      pane.getByRole("button", { name: "Open the later copy" }),
    ).toHaveCount(0);
  },
);

test(
  "an earlier copy leads to the later copy of that draft while a newer draft has the card",
  { tag },
  async ({ page }) => {
    await prepareDrafts(page, {
      drafts: [firstDraft, repeatedDraft, secondDraft],
    });
    await expect(draftCard(page, 2)).toHaveCount(1);
    await expect(draftCard(page, 1)).toHaveCount(0);
    await older(page, true).click();
    const pane = reportPane(page);
    await pane.getByRole("button", { name: "Open the later copy" }).click();
    await expect(pane.getByText(/Report · Draft 1/)).toBeVisible();
    await pane
      .getByRole("button", { name: "Open draft 2", exact: true })
      .click();
    await expect(pane.getByText(/Report · Draft 2/)).toBeVisible();
  },
);

test(
  "saving an earlier format leaves the later format available to keep",
  { tag },
  async ({ page }) => {
    const readings = await prepareDrafts(page);
    await older(page).click();
    const save = await reportDialog(page, "Save to My files");
    for (const label of REPORT_LABELS.slice(1)) {
      await save.getByRole("checkbox", { name: new RegExp(label) }).uncheck();
    }
    await save
      .getByRole("button", { name: "Save 1 file", exact: true })
      .click();
    await expect(save).toHaveCount(0);
    expect(readings.saved).toEqual([firstDraft.files[0]]);
    await reportPane(page)
      .getByRole("button", { name: "Open draft 2", exact: true })
      .click();
    const newer = await reportDialog(page, "Save to My files");
    const pdf = newer.getByRole("checkbox", { name: /PDF report/ });
    await expect(pdf).toBeEnabled();
    await expect(pdf).toBeChecked();
    await expect(newer.getByText("Already in My files")).toHaveCount(0);
  },
);

test(
  "the newest report describes sharing of an earlier draft and can take those files back",
  { tag },
  async ({ page }) => {
    const readings = await prepareDrafts(page);
    await older(page).click();
    const share = await reportDialog(page, "Share with everyone…");
    await share
      .getByRole("checkbox", { name: /Editable Word report/ })
      .uncheck();
    await share.getByRole("button", { name: "Share 2 files" }).click();
    const pane = reportPane(page);
    await pane
      .getByRole("button", { name: "Open draft 2", exact: true })
      .click();
    await expect(
      pane.getByText(
        "Draft 1 is shared with everyone at the company. This draft is not. People who open the shared files see the earlier figures.",
      ),
    ).toBeVisible();
    await pane.getByRole("button", { name: "Share this draft…" }).click();
    const newerSharing = page.getByRole("dialog", {
      name: "Share with everyone",
    });
    await expect(newerSharing.getByRole("checkbox")).toHaveCount(3);
    await page.keyboard.press("Escape");
    await closeReportPane(page);
    const line = page.getByText(
      "Draft 1 is shared with everyone. This draft is not.",
      { exact: true },
    );
    await expect(line).toBeVisible();
    await draftCard(page, 2).click();
    await reportPane(page)
      .getByRole("button", { name: "Stop sharing draft 1" })
      .click();
    await expect
      .poll(() => readings.removed)
      .toEqual([firstDraft.files[0], firstDraft.files[2]]);
    await expect(
      reportPane(page).getByRole("button", { name: "Stop sharing draft 1" }),
    ).toHaveCount(0);
    await closeReportPane(page);
    await expect(line).toHaveCount(0);
  },
);

for (const failedWithheld of [false, true]) {
  test(
    `a result that was not produced persists after a ${failedWithheld ? "failed" : "finished"} tool step`,
    { tag },
    async ({ page }) => {
      await page.clock.install();
      await prepareDrafts(page, { withheld: true, failedWithheld });
      await expect(draftCard(page, 2)).toHaveCount(1);
      await expect(
        page.getByRole("button", {
          name: new RegExp(`^Open ${withheldTitle}, report`),
        }),
      ).toHaveCount(0);
      const detail = page.getByRole("button", { name: "See what was checked" });
      await expect(
        page.getByText("No report was made.", { exact: true }),
      ).toBeVisible();
      await expect(
        page.getByText(withheldReason, { exact: true }),
      ).toBeVisible();
      await page.clock.fastForward(31_000);
      await older(page).scrollIntoViewIfNeeded();
      await detail.scrollIntoViewIfNeeded();
      await detail.click();
      const pane = reportPane(page);
      await expect(
        pane.getByText("Report · not made", { exact: true }),
      ).toBeVisible();
      await expect(
        pane.getByRole("note").filter({ hasText: withheldReason }),
      ).toHaveClass(/bg-bad-bg/);
      await expect(
        pane.getByTestId("returned-file-actions").getByRole("button"),
      ).toHaveCount(1);
      await pane.getByRole("button", { name: "More", exact: true }).click();
      const more = page.getByRole("dialog", { name: withheldTitle });
      const actions = more
        .getByRole("button")
        .filter({ hasNotText: /^Close$/ });
      await expect(actions.getByText("Go to a section")).toBeVisible();
      await expect(actions.getByText(/Share|Download|Save/)).toHaveCount(0);
    },
  );
}
