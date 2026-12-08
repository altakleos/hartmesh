import { expect, test } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "../e2e/utils/mock-api";

test("the sign-in action returns to the same conversation with its draft", async ({
  page,
  context,
  baseURL,
}) => {
  const path = `/workspace/chats/${MOCK_THREAD_ID}`;
  const account = {
    id: "default",
    email: "member@example.test",
    system_role: "user",
    needs_setup: false,
  };
  const session = "blocking-screen-session";
  let authenticated = true;
  await context.addCookies([
    { name: "access_token", value: session, url: baseURL! },
  ]);
  mockLangGraphAPI(page, {
    threads: [{ thread_id: MOCK_THREAD_ID, title: "Warehouse inventory" }],
  });
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      status: authenticated ? 200 : 401,
      json: authenticated ? account : { detail: "Not authenticated" },
    }),
  );
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({
      json: {
        needs_setup: false,
        auth_mode: "local",
        password_enabled: true,
      },
    }),
  );
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({ json: { providers: [] } }),
  );
  await page.route("**/api/v1/auth/login/local", async (route) => {
    authenticated = true;
    await context.addCookies([
      { name: "access_token", value: session, url: baseURL! },
    ]);
    await route.fulfill({ status: 200, json: {} });
  });
  await page.route(
    `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs/stream`,
    async (route) => {
      authenticated = false;
      await context.clearCookies({ name: "access_token" });
      await route.fulfill({ status: 401, json: { detail: "Session expired" } });
    },
  );
  await page.setViewportSize({ width: 360, height: 640 });
  await page.goto(path);
  const field = page.getByRole("textbox", { name: "Message", exact: true });
  const draft = "Check the quantities on the second shelf.";
  await field.fill(draft);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(field).toHaveValue(draft);
  await page
    .getByTestId("composer-status")
    .getByRole("link", { name: "Sign in" })
    .click();
  await expect(page).toHaveURL(/\/login\?next=/);
  expect(new URL(page.url()).searchParams.get("next")).toBe(path);
  await page.locator('input[type="email"]').fill(account.email);
  await page.locator('input[type="password"]').fill("fixture-password");
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await expect(page).toHaveURL(path);
  await expect(field).toHaveValue(draft);
});
