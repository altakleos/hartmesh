/** Real product UI, deterministic request APIs; SQL and native storage have separate gates. */
import { expect, test } from "@playwright/test";

import { prepareAttention } from "../e2e/utils/attention";

test("Attention shows a question without opening the synth and replies without a run", async ({
  page,
}) => {
  const { rows, replies } = await prepareAttention(page, 1);
  const row = rows[0]!;
  let runs = 0;
  let overviews = 0;
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && /\/runs(?:\/|$)/.test(path)) runs++;
  });
  page.on("framenavigated", (frame) => {
    // Production Link prefetches are not visits to the synth's page.
    if (
      frame === page.mainFrame() &&
      new URL(frame.url()).pathname === "/workspace/instances"
    )
      overviews++;
  });
  await page.goto("/workspace/chats");
  await page.getByRole("link", { name: /Attention/ }).click();
  await page.getByRole("button", { name: /Which dock.*Freight clerk/ }).click();
  await expect(
    page.getByRole("heading", { name: row.work_objective }),
  ).toBeVisible();
  await page
    .getByLabel("Your answer", { exact: true })
    .fill("Use the revised installation guide.");
  await page.getByRole("button", { name: "Save only" }).click();
  await expect(page.getByText(/Your answer is saved/)).toBeVisible();
  await expect(
    page.getByText("Use the revised installation guide.", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("tab", { name: "Answered" })).toBeVisible();
  expect(runs).toBe(0);
  expect(overviews).toBe(0);
  expect(replies).toHaveLength(1);
  expect(replies[0]).not.toHaveProperty("action");
});
