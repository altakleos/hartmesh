import { expect, test } from "@playwright/test";

import { workInstance } from "../fixtures/agent-work";

import { openConversationMenu } from "./utils/conversation-menu";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

test("a conversation shows a busy job, then its saved deadline and the owner's stop", async ({
  page,
}) => {
  const agent = workInstance();
  mockLangGraphAPI(page, {
    features: { agentInstancesEnabled: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Research requests",
        messages: [
          { id: "request", type: "human", content: "Check both entries." },
        ],
        agent_instance: {
          id: agent.id,
          name: agent.name,
          status: agent.status,
          requester_id: "default",
        },
      },
    ],
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agent_instances: { enabled: true, execution: "ready" },
        subagent_batches: {
          enabled: true,
          worker_running: true,
          repository_available: true,
        },
      },
    }),
  );
  await page.route(
    (url) => url.pathname === "/api/agent-instances/" + agent.id,
    (route) => route.fulfill({ json: agent }),
  );
  let stopped = false;
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/subagent-batches*`,
    (route) =>
      route.fulfill({
        json: [
          {
            id: "comparison",
            title: "Check both entries",
            subagent_type: "general-purpose",
            status: stopped ? "completed" : "running",
            total_items: 2,
            max_live_items: 2,
            max_running_items: 1,
            counts: {
              pending: 0,
              queued: 0,
              leased: 0,
              running: stopped ? 0 : 1,
              succeeded: 1,
              failed: 0,
              cancelled: stopped ? 1 : 0,
            },
            follow_up: stopped
              ? {
                  state: "ended",
                  reason: "stopped_by_manager",
                  finished: 1,
                  total: 2,
                  timed_out: 1,
                }
              : { state: "working", finished: 1, total: 2 },
            controls: stopped ? [] : ["cancel"],
          },
        ],
      }),
  );
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/subagent-batches/comparison/items*`,
    (route) =>
      route.fulfill({
        json: [
          {
            id: "second",
            item_key: "Second entry",
            status: "cancelled",
            stop_reason: "time_limit",
            error: "Not run: time limit.",
          },
        ],
      }),
  );

  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  const busy = page.getByText(
    "This conversation is busy until the large job ends.",
  );
  await expect(busy).toBeVisible();
  await openConversationMenu(page);
  await page.getByTestId("subagent-batches-trigger").click();
  const drawer = page.getByRole("dialog", { name: "Subagent batches" });
  await expect(drawer).toContainText("Working in this conversation.");
  stopped = true;
  await expect(drawer).toContainText("Stopped by the synth's owner.");
  await expect(drawer).toContainText(
    "1 of 2 checks finished. Time limit reached.",
  );
  await expect(busy).toHaveCount(0);
  await drawer.getByRole("button", { name: "View items" }).click();
  await expect(drawer).toContainText(
    "This check did not finish before the time limit.",
  );
});

test("a stale retry refreshes the item before the owner can repeat earlier work @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipt checks",
        messages: [
          { id: "request", type: "human", content: "Check receipts." },
        ],
      },
    ],
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        subagent_batches: {
          enabled: true,
          worker_running: true,
          repository_available: true,
        },
      },
    }),
  );
  const base = `**/api/threads/${MOCK_THREAD_ID}/subagent-batches`;
  const requests: unknown[] = [];
  let retried = false;
  let anotherAttempt = false;
  await page.route(`${base}?*`, (route) =>
    route.fulfill({
      json: [
        {
          id: "reports",
          title: "Check receipts",
          subagent_type: "general-purpose",
          status: "failed",
          total_items: 1,
          max_live_items: 1,
          max_running_items: 1,
          counts: {
            pending: 0,
            queued: 0,
            running: 0,
            leased: 0,
            succeeded: 0,
            failed: 1,
            cancelled: 0,
          },
        },
      ],
    }),
  );
  const item = { id: "receipt", item_key: "Receipt", status: "failed" };
  await page.route(`${base}/reports/items?*`, (route) =>
    route.fulfill({
      json: [
        requests.length === 0
          ? { ...item, retry_token: "old" }
          : !retried
            ? {
                ...item,
                retry_token: anotherAttempt ? "another-failure" : "new",
                stop_reason: "model_stream_interrupted",
                result_preview: "One receipt matched.",
              }
            : { ...item, status: "pending" },
      ],
    }),
  );
  let releaseRetry!: () => void;
  const retryResponse = new Promise<void>((resolve) => {
    releaseRetry = resolve;
  });
  await page.route(`${base}/reports/items/receipt/retry`, async (route) => {
    requests.push(route.request().postDataJSON());
    if (requests.length > 1) {
      await retryResponse;
      retried = true;
    }
    return requests.length === 1
      ? route.fulfill({
          status: 409,
          json: {
            detail: {
              code: "batch_item_retry_conflict",
              message:
                "This item could not be retried. Check the latest result before trying again.",
            },
          },
        })
      : route.fulfill({ json: { ...item, status: "pending" } });
  });

  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await openConversationMenu(page);
  await page.getByTestId("subagent-batches-trigger").click();
  const drawer = page.getByRole("dialog", { name: "Subagent batches" });
  await drawer.getByRole("button", { name: "View items" }).click();
  await drawer.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(
    page.getByText(
      "This item could not be retried. Check the latest result before trying again.",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(drawer).toContainText("One receipt matched.");
  const review = drawer.getByRole("button", { name: "Review retry" });
  await review.click();
  const confirmation = page.getByRole("dialog", { name: "Retry “Receipt”?" });
  await expect(confirmation).toContainText("Earlier actions may run again.");
  await page.keyboard.press("Escape");
  await expect(review).toBeFocused();
  expect(requests).toEqual([
    { retry_token: "old", confirm_interruption: false },
  ]);
  await review.press("Enter");
  await expect(confirmation).toBeVisible();
  // A retry in another tab makes this review obsolete before we submit it.
  retried = true;
  const itemRow = drawer.getByRole("group", { name: "Receipt", exact: true });
  await expect(confirmation).toHaveCount(0);
  await expect(itemRow).toContainText("pending");
  await expect(itemRow).toBeFocused();
  expect(requests).toEqual([
    { retry_token: "old", confirm_interruption: false },
  ]);
  anotherAttempt = true;
  retried = false;
  await expect(review).toBeVisible();
  await review.press("Enter");
  await confirmation
    .getByRole("button", { name: "Retry", exact: true })
    .press("Enter");
  try {
    await expect(review).toBeDisabled();
    await expect(itemRow).toBeFocused();
  } finally {
    releaseRetry();
  }
  await expect(drawer).toContainText("pending");
  await expect(review).toHaveCount(0);
  await expect(itemRow).toBeFocused();
  // The item fits flush against its scroll area, so the entire ring must fit inside it.
  await expect(itemRow).toHaveCSS("outline-offset", "-2px");
  expect(requests).toEqual([
    { retry_token: "old", confirm_interruption: false },
    { retry_token: "another-failure", confirm_interruption: true },
  ]);
});

test("a stopped worker explains why failed items cannot be retried @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Receipt checks",
        messages: [
          { id: "request", type: "human", content: "Check receipts." },
        ],
      },
    ],
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        subagent_batches: {
          enabled: true,
          worker_running: false,
          repository_available: true,
        },
      },
    }),
  );
  const base = `**/api/threads/${MOCK_THREAD_ID}/subagent-batches`;
  await page.route(`${base}?*`, (route) =>
    route.fulfill({
      json: [
        {
          id: "reports",
          title: "Check receipts",
          subagent_type: "general-purpose",
          status: "failed",
          total_items: 2,
          max_live_items: 1,
          max_running_items: 1,
          counts: {
            pending: 0,
            queued: 0,
            running: 0,
            leased: 0,
            succeeded: 0,
            failed: 2,
            cancelled: 0,
          },
        },
      ],
    }),
  );
  await page.route(`${base}/reports/items?*`, (route) =>
    route.fulfill({
      json: [
        {
          id: "one",
          item_key: "Receipt",
          status: "failed",
          retry_token: "one",
          stop_reason: "model_stream_interrupted",
          result_preview: "One receipt matched.",
        },
        {
          id: "two",
          item_key: "Invoice",
          status: "failed",
          retry_token: "two",
          error: "The file could not be read.",
        },
      ],
    }),
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await openConversationMenu(page);
  await page.getByTestId("subagent-batches-trigger").click();
  const drawer = page.getByRole("dialog", { name: "Subagent batches" });
  await drawer.getByRole("button", { name: "View items" }).click();
  for (const [item, name] of [
    ["Receipt", "Review retry"],
    ["Invoice", "Retry"],
  ] as const) {
    const row = drawer.getByRole("group", { name: item, exact: true });
    const retry = row.getByRole("button", { name, exact: true });
    await expect(retry).toBeDisabled();
    await expect(retry).toHaveAccessibleDescription(
      "You can retry when the batch worker is running.",
    );
    const reason = row.getByText(
      "You can retry when the batch worker is running.",
    );
    await reason.scrollIntoViewIfNeeded();
    await expect(reason).toBeInViewport({ ratio: 1 });
  }
});
