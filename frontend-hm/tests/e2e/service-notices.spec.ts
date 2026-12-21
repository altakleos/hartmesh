import { expect, test, type Page } from "@playwright/test";

import type { Connections } from "../../src/core/connections/types";
import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const ADMIN_LEFT_OUT =
  "An administrator changes that policy in the Sample Suite console.";
const ADMIN_BLOCK =
  "An administrator can allow this in the Sample Suite console, under Security and App access.";

function notice(kind: "left_out" | "blocked", lines: [string, string][]) {
  return {
    kind,
    service_id: "sample-mail",
    vendor: "Sample Suite",
    lines: lines.map(([en, zh]) => ({ en, zh })),
    admin:
      kind === "left_out"
        ? {
            en: ADMIN_LEFT_OUT,
            zh: "管理员可在 Sample Suite 控制台中更改该策略。",
          }
        : {
            en: ADMIN_BLOCK,
            zh: "管理员可在 Sample Suite 控制台的 Security 与 App access 中允许此操作。",
          },
  };
}

const messages = [
  { id: "ask", type: "human", content: "What came in from the auditors?" },
  {
    id: "search",
    type: "ai",
    content: "",
    tool_calls: [{ id: "c1", name: "sample-mail_search_messages", args: {} }],
  },
  {
    id: "found",
    type: "tool",
    name: "sample-mail_search_messages",
    tool_call_id: "c1",
    content: "Found 3 messages.",
    artifact: {
      service_notice: notice("left_out", [
        [
          "Sample Suite held back 2 messages under a company policy.",
          "Sample Suite 按公司策略保留了 2 封邮件，未提供。",
        ],
      ]),
    },
  },
  {
    id: "send",
    type: "ai",
    content: "",
    tool_calls: [{ id: "c2", name: "sample-mail_send_message", args: {} }],
  },
  {
    id: "refused",
    type: "tool",
    name: "sample-mail_send_message",
    tool_call_id: "c2",
    status: "error",
    content: "Error: Tool 'sample-mail_send_message' failed: refused.",
    artifact: { service_notice: notice("blocked", []) },
  },
  {
    id: "answer",
    type: "ai",
    content: "Three messages came in; I could not send the reply.",
  },
];

async function open(page: Page, role: "admin" | "user", history = messages) {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Auditors",
        messages: history,
      } as never,
    ],
  });
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "default",
        email: "reader@example.test",
        system_role: role,
        needs_setup: false,
      },
    }),
  );
  const view: Connections = {
    administrator: role === "admin",
    categories: sampleCategories,
    reason: null,
    sign_in: true,
    return_address: "https://workspace.example.org/api/connections/callback",
    returned: null,
    services: [exampleService("sample-mail")],
  };
  await page.route(/\/api\/connections(?:\?|$)/, (route) =>
    route.fulfill({ json: view }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
}

test("a member reads the held-back line beneath the answer and the block card @phone", async ({
  page,
}) => {
  await open(page, "user");
  const leftOut = page.locator("[data-service-notice=left_out]");
  await expect(leftOut.locator("p")).toHaveText(
    [
      "Sample Suite held back 2 messages under a company policy.",
      "Ask an administrator if you need them.",
    ],
    { timeout: 30000 },
  );
  const card = page.locator("[data-service-notice=blocked]");
  await expect(card.getByText("Blocked at Sample Suite")).toBeVisible();
  await expect(card).toContainText(
    "Your company's Sample Suite administrator does not let",
  );
  await expect(card).toContainText("Ask an administrator if you need it.");
  const html = await page.content();
  expect(html).not.toContain(ADMIN_LEFT_OUT);
  expect(html).not.toContain(ADMIN_BLOCK);
});

test("a long service name wraps inside the card @workspace-smoke", async ({
  page,
}) => {
  const vendor = "A".repeat(140);
  const history = structuredClone(messages);
  const blocked = history.find((message) => message.id === "refused")!;
  blocked.artifact!.service_notice.vendor = vendor;
  await page.setViewportSize({ width: 320, height: 640 });
  await open(page, "user", history);
  const card = page.getByRole("complementary", {
    name: "Blocked at " + vendor,
  });
  await expect(card).toBeVisible();
  const fits = await card.evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    return (
      element.scrollWidth <= element.clientWidth + 1 &&
      bounds.right <= window.innerWidth &&
      bounds.left >= 0
    );
  });
  expect(fits).toBe(true);
});

test("an administrator reads the pack's own sentences @phone", async ({
  page,
}) => {
  await open(page, "admin");
  await expect(page.locator("[data-service-notice=left_out]")).toContainText(
    ADMIN_LEFT_OUT,
    { timeout: 30000 },
  );
  await expect(page.getByText(ADMIN_BLOCK)).toBeVisible();
  await expect(page.getByText(/Ask an administrator/)).toHaveCount(0);
});
