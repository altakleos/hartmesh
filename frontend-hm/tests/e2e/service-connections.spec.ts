import { expect, test } from "@playwright/test";

import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";
import { adminService, connection } from "../fixtures/connection-rows";

import { dismissSavedOffer, savedOffer } from "./utils/connection-offer";
import { mockLangGraphAPI } from "./utils/mock-api";

const sampleMail = {
  ...exampleService("sample-mail"),
  company: { state: "needs-reconnect" },
};
const ready = {
  administrator: false,
  reason: null,
  sign_in: true,
  return_address: null,
  returned: null,
  services: [sampleMail],
  catalogue: "ready",
  categories: sampleCategories,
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
                id: "offer-sample-mail",
                name: "suggest_connection",
                args: { service_id: "sample-mail" },
              },
            ],
          },
          {
            type: "tool",
            id: "offer-result",
            tool_call_id: "offer-sample-mail",
            name: "suggest_connection",
            content: "Offer Sample Mail.",
            artifact: {
              connection_card: {
                kind: "connect",
                service_id: "sample-mail",
                service_name: "Sample Mail",
              },
            },
          },
          {
            type: "ai",
            id: "answer",
            content: "Connect Sample Mail and ask me again.",
          },
        ],
      },
    ],
  });
  await page.route("**/api/connections", (route) =>
    route.fulfill({ json: ready }),
  );
  await page.route("**/api/connections/sample-mail/sign-in", (route) =>
    route.fulfill({ status: 409, json: { reason: "setup-needed" } }),
  );
  await page.goto(path);
  const offer = savedOffer(page, "Sample Mail");
  const start = page.waitForRequest("**/api/connections/sample-mail/sign-in");
  await offer.getByRole("button", { name: "Connect", exact: true }).click();
  expect((await start).postDataJSON()).toEqual({
    scope: "personal",
    return_to: path,
  });
  await dismissSavedOffer(page, "Sample Mail");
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
      const service = {
        ...ready.services[0]!,
      };
      const signInPath = "**/api/connections/sample-mail/sign-in";
      let privateReads = 0;
      await page.route("**/api/mcp/**", (r) => {
        privateReads++;
        return r.fulfill({ status: 403, json: {} });
      });
      await page.route("**/api/connections", (r) =>
        r.fulfill({ json: { ...ready, services: [service] } }),
      );
      await page.route(signInPath, (r) =>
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
      const start = page.waitForRequest(signInPath);
      await panel
        .getByRole("listitem")
        .filter({ hasText: service.name })
        .getByRole("button")
        .click();
      const serviceSheet = page.getByRole("dialog");
      await serviceSheet
        .getByRole("button", { name: lang.connect, exact: true })
        .click();
      expect((await start).postDataJSON()).toEqual({
        scope: "personal",
        return_to: "/workspace/chats/new?settings=connections",
      });
      await expect(serviceSheet.getByRole("alert")).toContainText(service.name);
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
        services: [
          adminService("sample-mail", 1, {
            company: connection({
              state: "needs-reconnect",
              state_reason: "token-refused",
            }),
          }),
        ],
        returned: returned
          ? {
              service_id: "sample-mail",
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
  await expect(page.getByText(/Sample Mail said: <a href=/)).toBeVisible();
  await expect(page).toHaveURL(
    /settings=connections&display=keep&connections_page=company$/,
  );
  expect(consumed).toBe(1);
  await expect(page.getByRole("link", { name: "failure" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByText(/Sample Mail said: <a href=/)).toHaveCount(0);
  expect(consumed).toBe(1);
});
