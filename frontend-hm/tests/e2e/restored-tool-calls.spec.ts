import { expect, test } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const report = "/mnt/user-data/outputs/quarter/regional-stock-report.md";
const planned = "/mnt/user-data/outputs/quarter/never-made.md";
const count = "Compare the counts with the reorder points";

const call = (id: string, name: string, args: object) => ({
  id,
  name,
  // Arguments saved as text inside a list saved as text.
  args: JSON.stringify(args),
});
const ai = (id: string, content: string, calls: object[] = []) => ({
  type: "ai",
  id,
  content,
  run_id: "run-1",
  ...(calls.length ? { tool_calls: JSON.stringify(calls) } : {}),
});
const result = (id: string, extra: object = {}) => ({
  type: "tool",
  id: `result-${id}`,
  tool_call_id: id,
  content: "OK",
  run_id: "run-1",
  ...extra,
});
const question = {
  type: "human",
  id: "question",
  content: "Which shelves need stock?",
};

test("@phone saved tool calls stored as text come back as steps and files", async ({
  page,
}, info) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Stock count",
        messages: [
          question,
          ai("count", "Counting the shelves first.", [
            call("c1", "bash", {
              description: count,
              command: "python3 shelves.py",
            }),
          ]),
          result("c1"),
          ai("check", "", [
            call("c2", "bash", {
              description: "Check the supplier list",
              command: "python3 suppliers.py",
            }),
          ]),
          result("c2", { status: "error", content: "exit 1" }),
          ai("give", "", [
            call("c3", "present_files", { filepaths: [report, planned] }),
          ]),
          result("c3", {
            name: "present_files",
            additional_kwargs: { presented_files: [report] },
          }),
          ai("answer", "Two shelves need stock."),
        ],
      },
    ],
  });
  await page.goto(chat);
  await expect(page.getByText("Two shelves need stock.")).toBeVisible();

  // Only the file the server recorded is offered.
  await expect(page.getByText(/regional-stock-report/).first()).toBeVisible();
  await expect(page.getByText(/never-made/)).toHaveCount(0);

  const steps = page.getByRole("button", { name: /^2 steps/ });
  await expect(steps).toBeVisible();
  if ((await steps.getAttribute("aria-expanded")) !== "true")
    await steps.click();
  await expect(
    page.locator("summary").filter({ hasText: count }),
  ).toBeVisible();
  await expect(
    page.getByText("Did not finish: Check the supplier list"),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
  await page.screenshot({ path: info.outputPath("restored-steps.png") });
});

test("@phone a saved call with no result offers no file and claims nothing", async ({
  page,
}, info) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Stock count",
        messages: [
          question,
          ai("write", "Writing the report now.", [
            call("w1", "write_file", { path: planned, content: "# Report" }),
            call("p1", "present_files", { filepaths: [planned] }),
          ]),
        ],
      },
    ],
  });
  await page.goto(chat);
  await expect(page.getByText("Writing the report now.")).toBeVisible();
  await expect(page.getByText(/^Made \d/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /download/i })).toHaveCount(0);
  // Unfinished work is not a reply that can be branched.
  await expect(page.getByTestId("latest-reply-actions")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("unanswered-call.png") });
});
