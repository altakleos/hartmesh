import { readFile } from "node:fs/promises";

import { expect, test, type Locator, type Page } from "@playwright/test";
import axe from "axe-core";
import { unzipSync } from "fflate";

import { expectPressableTarget } from "./utils/pressable-target";
import {
  openReport,
  prepareReport,
  reportCard,
  reportDialog,
  reportFooter,
  reportPane,
  REPORT_FILES,
  REPORT_LABELS,
  REPORT_TITLE,
} from "./utils/report-result";

const tag = ["@phone"];
const transcript = (page: Page) => page.getByTestId("main-message-list");
function deferred() {
  let resolve = () => undefined as void;
  const promise = new Promise<void>((reply) => {
    resolve = reply;
  });
  return { promise, resolve };
}

test(
  "the view arrives as one report and leaves working files in the conversation index",
  { tag },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await prepareReport(page);
    const card = reportCard(page);
    await expect(card).toHaveAccessibleName(
      `Open ${REPORT_TITLE}, report, PDF, Word, Excel`,
    );
    const group = page.getByRole("list", { name: "Report from this reply" });
    await expect(group.getByRole("listitem")).toHaveCount(1);
    const download = group.getByRole("button", {
      name: `Download ${REPORT_TITLE}. Choose a file`,
    });
    await expectPressableTarget(download, 44);
    await expectPressableTarget(card, 44);
    await expect(
      transcript(page).getByText(/\.view\.json|JSON|dispatch\.(pdf|docx|xlsx)/),
    ).toHaveCount(0);
    await page.getByTestId("conversation-more").click();
    await page
      .getByRole("button", { name: /Files in this conversation/ })
      .click();
    const files = page.getByRole("dialog", {
      name: "Files in this conversation",
    });
    await expect(files.getByText(REPORT_TITLE, { exact: true })).toHaveCount(1);
    await expect(files.getByText(/dispatch\.(pdf|docx|xlsx)/)).toHaveCount(0);
    await files.getByText("5 working files").click();
    await expect(files.getByText("Data file")).toHaveCount(2);
    await expect(
      files.getByRole("link", { name: "Download dispatch.view.json" }),
    ).toHaveAttribute("download", "");
  },
);

test(
  "the loading placeholder holds the report card height and prevents premature cards",
  { tag },
  async ({ page }) => {
    const held = deferred();
    await prepareReport(page, { holdView: held.promise });
    const loading = page
      .getByText("Getting the report…", { exact: true })
      .locator("..");
    await expect(loading).toBeVisible();
    await expect(
      transcript(page).getByText(/dispatch\.(pdf|docx|xlsx)/),
    ).toHaveCount(0);
    const before = (await loading.boundingBox())!.height;
    held.resolve();
    await expect(reportCard(page)).toBeVisible();
    const after = (await page
      .getByRole("list", { name: "Report from this reply" })
      .getByRole("listitem")
      .boundingBox())!.height;
    expect(after).toBe(before);
  },
);

test(
  "a turn without a view keeps its ordinary files including runtime files",
  { tag },
  async ({ page }) => {
    await prepareReport(page, { ordinary: true });
    await expect(
      transcript(page).getByRole("button", { name: /Open dispatch.pdf/ }),
    ).toBeVisible();
    await expect(
      transcript(page).getByRole("button", { name: /Open totals.json/ }),
    ).toBeVisible();
    await expect(reportCard(page)).toHaveCount(0);
  },
);

test(
  "the report uses narrow facts, headed notices, sticky tables, and natural-sized pictures",
  { tag },
  async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await prepareReport(page);
    await openReport(page);
    const pane = reportPane(page);
    const body = pane.getByTestId("artifact-view");
    await expect(
      pane.getByText("Report · PDF, Word, Excel").first(),
    ).toBeVisible();
    const labels = await body
      .locator("dl dt")
      .evaluateAll((nodes) =>
        nodes.map((node) => node.getBoundingClientRect().top),
      );
    expect(labels).toHaveLength(5);
    expect(labels).toEqual([...new Set(labels)]);
    const heading = body.getByRole("heading", { name: "Checks", exact: true });
    await expect(heading).toBeInViewport();
    const block = body.getByRole("note");
    await expect(block).toHaveCount(1);
    for (const prefix of ["Note:", "OK:", "Check this:", "Problem:"])
      await expect(block.getByText(prefix, { exact: true })).toHaveCount(1);
    await expect(block.getByText("Checked during preparation.")).toHaveCount(1);
    await expect(
      body.getByRole("heading", { name: "Files", exact: true }),
    ).toHaveCount(0);
    const table = body.getByRole("region", {
      name: "Table: Dispatches by route. Scroll sideways for more columns.",
    });
    await table.scrollIntoViewIfNeeded();
    await table.focus();
    await expect(table).toBeFocused();
    const first = table.getByRole("columnheader", {
      name: "Route",
      exact: true,
    });
    const start = (await first.boundingBox())!;
    expect(start.width).toBeGreaterThanOrEqual(112);
    expect(start.width).toBeLessThanOrEqual(150);
    await table.evaluate((element) => {
      element.scrollLeft = element.scrollWidth;
    });
    await expect(body.getByText("End of the table.")).toBeVisible();
    expect(
      Math.abs((await first.boundingBox())!.x - start.x),
    ).toBeLessThanOrEqual(1);
    const broad = body.getByAltText("Collections by route chart");
    const small = body.getByAltText("Carriers in use chart");
    await expect(broad).toHaveJSProperty("naturalWidth", 1280);
    await expect(small).toHaveJSProperty("naturalWidth", 300);
    expect((await broad.boundingBox())!.width).toBeLessThanOrEqual(440);
    expect((await small.boundingBox())!.width).toBe(300);
  },
);

test(
  "More offers report actions only and a section receives focus",
  { tag },
  async ({ page }) => {
    await prepareReport(page);
    await openReport(page);
    const more = await reportDialog(page, "More");
    await expect(more.getByRole("button")).toHaveCount(3);
    await expect(
      more.getByRole("button", { name: /^Share with everyone…/ }),
    ).toBeVisible();
    await more.getByRole("button", { name: "Go to a section" }).click();
    const sections = page.getByRole("dialog", { name: "Go to a section" });
    await sections.getByRole("button", { name: "Dispatches by route" }).click();
    const heading = reportPane(page).getByRole("heading", {
      name: "Dispatches by route",
    });
    await expect(heading).toBeFocused();
    const article = reportPane(page).getByTestId("artifact-view");
    expect(
      Math.abs(
        (await article.boundingBox())!.y - (await heading.boundingBox())!.y,
      ),
    ).toBeLessThanOrEqual(2);
    await reportDialog(page, "More");
    await page.getByRole("button", { name: "Go to a section" }).click();
    await page
      .getByRole("dialog", { name: "Go to a section" })
      .getByRole("button", { name: "Next actions" })
      .click();
    const last = reportPane(page).getByRole("heading", {
      name: "Next actions",
    });
    await expect(last).toBeFocused();
    expect(
      Math.abs(
        (await article.boundingBox())!.y - (await last.boundingBox())!.y,
      ),
    ).toBeLessThanOrEqual(2);
    await expect(reportPane(page).locator(".cm-content")).toHaveCount(0);
  },
);

test(
  "a report downloads its named file or ZIP without a new tab",
  { tag },
  async ({ page }) => {
    const reads = await prepareReport(page);
    await openReport(page);
    const downloads = await reportDialog(page, "Download");
    for (const label of REPORT_LABELS)
      await expect(
        downloads.getByRole("button", { name: new RegExp(label) }),
      ).toBeEnabled();
    const first = page.waitForEvent("download");
    await downloads.getByRole("button", { name: /PDF report/ }).click();
    expect((await first).suggestedFilename()).toBe("dispatch.pdf");
    await expect(downloads).toHaveCount(0);
    await reportDialog(page, "Download");
    const second = page.waitForEvent("download");
    await downloads.getByRole("button", { name: /All 3 files/ }).click();
    const archive = await second;
    expect(
      Object.keys(
        unzipSync(new Uint8Array(await readFile(await archive.path()))),
      ),
    ).toHaveLength(3);
    expect(page.context().pages()).toHaveLength(1);
    expect(
      reads.downloads.filter((path) => path === REPORT_FILES[0]).length,
    ).toBe(2);
  },
);

test(
  "checking, failing, uncertain and missing files stay inside the download sheet",
  { tag },
  async ({ page }) => {
    const hold = deferred();
    let probes: "uncertain" | "all" | "missing" = "uncertain";
    await prepareReport(page, {
      holdChecks: hold.promise,
      exportStatus: (path, probe) =>
        !probe
          ? 500
          : probes === "missing"
            ? 404
            : probes === "uncertain" && path === REPORT_FILES[1]
              ? 503
              : 206,
    });
    await openReport(page);
    const downloads = await reportDialog(page, "Download");
    await expect(downloads.getByText("Checking the files…")).toBeVisible();
    hold.resolve();
    await expect(
      downloads.getByRole("button", { name: /Editable Word report/ }),
    ).toBeDisabled();
    await expect(downloads.getByText("Not checked yet")).toBeVisible();
    probes = "all";
    await downloads.getByRole("button", { name: "Check again" }).click();
    await expect(
      downloads.getByRole("button", { name: /Editable Word report/ }),
    ).toBeEnabled();
    await downloads.getByRole("button", { name: /PDF report/ }).click();
    await expect(
      downloads.getByText("PDF report could not be downloaded. Try again."),
    ).toBeVisible();
    probes = "missing";
    await page.keyboard.press("Escape");
    // Until the sheet has gone, another Escape is still the sheet's.
    await expect(downloads).toHaveCount(0);
    await expect(
      reportFooter(page).getByRole("button", { name: "Download", exact: true }),
    ).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(reportPane(page)).toHaveCount(0);
    await page.reload();
    await openReport(page);
    await reportDialog(page, "Download");
    await expect(
      downloads.getByText(
        "The files of this report are no longer available. Ask for the report again to get new ones.",
      ),
    ).toBeVisible();
  },
);

test(
  "saving validates the selection, prevents duplicate submits and retries the files that failed",
  { tag },
  async ({ page }) => {
    const hold = deferred();
    let failWord = true;
    const reads = await prepareReport(page, {
      holdSave: hold.promise,
      saveStatus: (path) => (failWord && path === REPORT_FILES[1] ? 500 : 200),
    });
    await openReport(page);
    const dialog = await reportDialog(page, "Save to My files");
    for (const label of REPORT_LABELS) {
      const checkbox = dialog.getByRole("checkbox", {
        name: new RegExp(label),
      });
      await expect(checkbox).toBeChecked();
      await checkbox.uncheck();
    }
    await dialog.getByRole("button", { name: "Save", exact: true }).click();
    await expect(dialog.getByRole("alert")).toHaveText(
      "Tick at least one file.",
    );
    expect(reads.saved).toHaveLength(0);
    for (const checkbox of await dialog.getByRole("checkbox").all())
      await checkbox.check();
    await dialog.getByRole("button", { name: "Save 3 files" }).click();
    const button = dialog.getByRole("button", { name: "Saving…" });
    await expect(button).toBeDisabled();
    await button.click({ force: true });
    expect(reads.saved).toEqual([REPORT_FILES[0]]);
    hold.resolve();
    await expect(
      reportPane(page).getByText(
        "Saved 2 of 3. Editable Word report could not be saved.",
      ),
    ).toBeVisible();
    const remaining = await reportDialog(page, "Save to My files");
    await expect(remaining.getByText("Already in My files")).toHaveCount(2);
    for (const label of [REPORT_LABELS[0], REPORT_LABELS[2]]) {
      const kept = remaining.getByRole("checkbox", { name: new RegExp(label) });
      await expect(kept).toBeChecked();
      await expect(kept).toBeDisabled();
    }
    await remaining
      .getByRole("button", { name: "Cancel", exact: true })
      .click();
    failWord = false;
    await page.clock.install();
    await reportPane(page).getByRole("button", { name: "Try again" }).click();
    await expect(
      reportFooter(page).getByRole("button", { name: "Saved", exact: true }),
    ).toBeDisabled();
    expect(reads.saved).toEqual([...REPORT_FILES, REPORT_FILES[1]]);
    const confirmation = reportPane(page).getByText(
      "Saved to My files, in Dispatch summaries: PDF report, Editable Word report, and Excel workbook.",
    );
    await expect(confirmation).toBeVisible();
    await page.clock.fastForward(31_000);
    await expect(confirmation).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(
      transcript(page).getByText("In My files: PDF, Word, Excel"),
    ).toBeVisible();
  },
);

test(
  "sharing offers confirmation, persistent card signs, and a single undo for all selected files",
  { tag },
  async ({ page }) => {
    const reads = await prepareReport(page);
    await openReport(page);
    const dialog = await reportDialog(page, "Share with everyone…");
    await expect(
      dialog.getByText(
        /Everyone at the company can open copies of the files you tick/,
      ),
    ).toBeVisible();
    await dialog
      .getByRole("checkbox", { name: /Editable Word report/ })
      .uncheck();
    await dialog.getByRole("button", { name: "Share 2 files" }).click();
    const pane = reportPane(page);
    await expect(
      pane.getByText(
        /Shared with everyone at the company: PDF report and Excel workbook/,
      ),
    ).toBeVisible();
    expect(reads.published).toEqual([REPORT_FILES[0], REPORT_FILES[2]]);
    const more = await reportDialog(page, "More");
    await expect(
      more.getByRole("button", {
        name: /Stop sharing with everyone.*Shared: PDF, Excel/,
      }),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await pane.getByRole("button", { name: "Undo", exact: true }).click();
    await expect
      .poll(() => reads.removed)
      .toEqual([
        "Dispatch summaries/dispatch.pdf",
        "Dispatch summaries/dispatch.xlsx",
      ]);
  },
);

test("single-file commands act directly", { tag }, async ({ page }) => {
  const reads = await prepareReport(page, { count: 1 });
  await openReport(page);
  const file = page.waitForEvent("download");
  await reportFooter(page)
    .getByRole("button", { name: "Download", exact: true })
    .click();
  expect((await file).suggestedFilename()).toBe("dispatch.pdf");
  await reportFooter(page)
    .getByRole("button", { name: "Save to My files", exact: true })
    .click();
  await expect(
    reportFooter(page).getByRole("button", { name: "Saved", exact: true }),
  ).toBeDisabled();
  await reportDialog(page, "More");
  await page
    .getByRole("dialog", { name: REPORT_TITLE })
    .getByRole("button", { name: /^Share with everyone/ })
    .click();
  await expect.poll(() => reads.published).toEqual([REPORT_FILES[0]]);
  await expect(page.getByRole("checkbox")).toHaveCount(0);
});

test(
  "an empty report has only section navigation",
  { tag },
  async ({ page }) => {
    await prepareReport(page, { count: 0 });
    await openReport(page);
    await expect(reportFooter(page).getByRole("button")).toHaveCount(1);
    const menu = await reportDialog(page, "More");
    await expect(menu.getByRole("button")).toHaveCount(2);
  },
);

for (const width of [320, 360, 768, 1280, 1920]) {
  for (const theme of ["light", "dark"]) {
    test(
      `report actions fit and stay keyboard-accessible at ${width} in ${theme}`,
      { tag: width === 360 ? tag : undefined },
      async ({ page, hasTouch }) => {
        await page.setViewportSize({ width, height: width < 768 ? 640 : 800 });
        await page.addInitScript(
          (value) => localStorage.setItem("theme", value),
          theme,
        );
        await prepareReport(page);
        await expect(reportCard(page)).toBeVisible();
        const minimum = width < 768 || hasTouch ? 44 : 36;
        await page.addScriptTag({ content: axe.source });
        const check = async (scope: Locator) => {
          await expect(scope).toBeVisible();
          for (const control of await scope
            .locator("button:enabled, a[href], input:enabled")
            .all()) {
            await expectPressableTarget(control, minimum);
          }
          expect(
            await scope.evaluate(async (element) =>
              (
                await (window as typeof window & { axe: typeof axe }).axe.run(
                  element,
                )
              ).violations.map((v) => v.id),
            ),
          ).toEqual([]);
          expect(
            await scope.evaluate(
              (element) => element.scrollWidth - element.clientWidth,
            ),
          ).toBeLessThanOrEqual(1);
        };
        await check(page.getByRole("list", { name: "Report from this reply" }));
        await openReport(page);
        const pane = reportPane(page);
        await check(pane);
        for (const name of [
          "Download",
          "Save to My files",
          "More",
          "Share with everyone…",
          "Go to a section",
        ] as const) {
          const trigger = reportFooter(page).getByRole("button", {
            name:
              name === "Share with everyone…" || name === "Go to a section"
                ? "More"
                : name,
            exact: true,
          });
          const layer =
            name === "Go to a section"
              ? await reportDialog(page, "More").then(async (menu) => {
                  await menu.getByRole("button", { name, exact: true }).click();
                  return page.getByRole("dialog", { name, exact: true });
                })
              : await reportDialog(page, name);
          await check(layer);
          await expect
            .poll(() =>
              layer.evaluate((element) =>
                element.contains(document.activeElement),
              ),
            )
            .toBe(true);
          await page.keyboard.press("Escape");
          await expect(layer).toHaveCount(0);
          await expect(trigger).toBeFocused();
        }
        await page.keyboard.press("Escape");
        await expect(pane).toHaveCount(0);
        await expect(reportCard(page)).toBeFocused();
      },
    );
  }
}
