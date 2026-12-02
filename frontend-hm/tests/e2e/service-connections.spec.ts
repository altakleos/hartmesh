import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";

const gmail = {
  service_id: "gmail",
  name: "Gmail",
  category: "mail-and-calendar",
  icon: "gmail",
  description: { en: "Mail and drafts.", zh: "邮件和草稿。" },
  status: "on",
  limited: { personal: false, company: true, shared_synth: true },
  offered: { personal: "sign-in", company: "sign-in" },
  personal: null,
  company: { state: "needs-reconnect" },
};
const ready = {
  administrator: false,
  reason: null,
  sign_in: true,
  return_address: null,
  returned: null,
  services: [gmail],
};

test("a saved chat offer signs in to the same conversation and dismisses only that offer", async ({
  page,
}) => {
  const threadId = "00000000-0000-0000-0000-000000000093";
  const path = "/workspace/chats/" + threadId;
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: threadId,
        title: "Read today's mail",
        messages: [
          {
            type: "human",
            id: "question",
            content: "What mail arrived today?",
          },
          {
            type: "ai",
            id: "offer",
            content: "",
            tool_calls: [
              {
                id: "offer-gmail",
                name: "suggest_connection",
                args: { service_id: "gmail" },
              },
            ],
          },
          {
            type: "tool",
            id: "offer-result",
            tool_call_id: "offer-gmail",
            name: "suggest_connection",
            content: "Offer Gmail.",
            artifact: {
              connection_card: {
                kind: "connect",
                service_id: "gmail",
                service_name: "Gmail",
              },
            },
          },
          {
            type: "ai",
            id: "answer",
            content: "Connect Gmail and ask me again.",
          },
        ],
      },
    ],
  });
  await page.route("**/api/connections", (route) =>
    route.fulfill({ json: ready }),
  );
  await page.route("**/api/connections/gmail/sign-in", (route) =>
    route.fulfill({ status: 409, json: { reason: "setup-needed" } }),
  );
  await page.goto(path);
  const offer = page
    .getByRole("complementary")
    .filter({ has: page.getByRole("heading", { name: "Connect Gmail?" }) });
  const start = page.waitForRequest("**/api/connections/gmail/sign-in");
  await offer.getByRole("button", { name: "Connect", exact: true }).click();
  expect((await start).postDataJSON()).toEqual({
    scope: "personal",
    return_to: path,
  });
  await offer.getByRole("button", { name: "Not now" }).click();
  await expect(offer).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByText("Connect Gmail and ask me again.", { exact: true }),
  ).toBeVisible();
  await expect(offer).toHaveCount(0);
});

for (const lang of [
  {
    locale: "en-US",
    connect: "Connect",
    company: "Needs reconnecting. Ask an administrator.",
    address: "Add by address",
    settings: "Settings",
  },
  {
    locale: "zh-CN",
    connect: "连接",
    company: "需要重新连接。请联系管理员。",
    address: "按地址添加",
    settings: "设置",
  },
]) {
  test(
    "personal catalogue in " +
      lang.locale +
      " preserves the old link and sends the conversation return path",
    async ({ page, baseURL }) => {
      await page
        .context()
        .addCookies([{ name: "locale", value: lang.locale, url: baseURL! }]);
      mockLangGraphAPI(page);
      let privateReads = 0;
      await page.route("**/api/mcp/**", (r) => {
        privateReads++;
        return r.fulfill({ status: 403, json: {} });
      });
      await page.route("**/api/connections", (r) => r.fulfill({ json: ready }));
      await page.route("**/api/connections/gmail/sign-in", (r) =>
        r.fulfill({ status: 409, json: { reason: "setup-needed" } }),
      );
      await page.goto("/workspace/chats/new?settings=tools");
      const panel = page.getByRole("dialog", { name: lang.settings });
      await expect(
        panel.getByText(lang.company, { exact: true }),
      ).toBeVisible();
      await expect(panel.getByText(lang.address, { exact: true })).toHaveCount(
        0,
      );
      const start = page.waitForRequest("**/api/connections/gmail/sign-in");
      await panel
        .getByRole("listitem")
        .filter({ hasText: "Gmail" })
        .getByRole("button", { name: lang.connect, exact: true })
        .click();
      expect((await start).postDataJSON()).toEqual({
        scope: "personal",
        return_to: "/workspace/chats/new?settings=connections",
      });
      await expect(panel.getByRole("alert")).toContainText("Gmail");
      expect(privateReads).toBe(0);
    },
  );
}
test("claims one sign-in return and renders administrator service detail as plain text", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  let consumed = 0;
  await page.route("**/api/connections*", (r) => {
    const returned =
      new URL(r.request().url()).searchParams.get("returned") === "1";
    if (returned) consumed++;
    return r.fulfill({
      json: {
        ...ready,
        administrator: true,
        returned: returned
          ? {
              service_id: "gmail",
              scope: "company",
              outcome: "declined",
              detail: "<a href='https://outside.invalid'>failure</a>",
            }
          : null,
      },
    });
  });
  await page.route("**/api/mcp/config", (r) =>
    r.fulfill({ json: { mcp_servers: {} } }),
  );
  await page.goto(
    "/workspace/chats/new?settings=connections&connection_return=1&display=keep",
  );
  await expect(page.getByText(/Gmail said: <a href=/)).toBeVisible();
  await expect(page).toHaveURL(/settings=connections&display=keep$/);
  expect(consumed).toBe(1);
  await expect(page.getByRole("link", { name: "failure" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByText(/Gmail said: <a href=/)).toHaveCount(0);
  expect(consumed).toBe(1);
});
