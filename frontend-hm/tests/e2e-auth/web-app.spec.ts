import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

test("public install links follow sign-in across client navigation", async ({
  page,
  request,
  browserName,
}) => {
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: true } }),
  );
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({ json: { providers: [] } }),
  );
  await page.goto("/login?next=%2Fworkspace%2Fchats%2Fsample");
  const setup = page.getByRole("link", { name: "Create admin account" });
  await expect(setup).toBeVisible();
  const manifest = page.locator('head link[rel="manifest"]');
  const touch = page.locator('head link[rel="apple-touch-icon"]');
  await expect(manifest).toHaveAttribute("href", "/manifest.webmanifest");
  await expect(touch).toHaveAttribute("sizes", "180x180");
  for (const link of [manifest, touch]) {
    await expect(link).toHaveAttribute("referrerpolicy", "no-referrer");
  }
  await expect(page.locator('head link[rel="icon"]')).toHaveCount(1);
  await expect(page).toHaveTitle("HartMesh");
  const result = await request.get("/manifest.webmanifest?extra=ignored");
  expect(result.status()).toBe(200);
  const data = (await result.json()) as {
    start_url: string;
    icons: { src: string }[];
  };
  expect(data.start_url).toBe("/workspace");
  const icon = await touch.getAttribute("href");
  expect(icon).toMatch(/^\/app-icons\/[a-f0-9]{64}\/180\.png$/);
  for (const path of [
    "/manifest.webmanifest",
    icon!,
    ...data.icons.map((item) => item.src),
  ]) {
    for (const response of [
      await request.head(path),
      await request.get(path),
    ]) {
      expect(response.status()).toBe(200);
      expect(response.headers()["set-cookie"]).toBeUndefined();
      expect(response.headers()["cache-control"]).toBe("no-store");
      expect(response.headers()["content-type"]).toBe(
        path.endsWith(".png") ? "image/png" : "application/manifest+json",
      );
    }
  }
  if (browserName === "chromium") {
    const session = await page.context().newCDPSession(page);
    const parsed = await session.send("Page.getAppManifest");
    expect(parsed.errors).toEqual([]);
    expect(JSON.parse(parsed.data!)).toEqual(data);
  }
  await page.evaluate(() => {
    document.documentElement.dataset.check = "same";
  });
  await setup.click();
  await expect(page).toHaveURL(/\/setup$/);
  await expect(manifest).toHaveCount(0);
  await expect(touch).toHaveCount(0);
  await page.goBack();
  await expect(setup).toBeVisible();
  await expect(manifest).toHaveCount(1);
  await expect(touch).toHaveAttribute("href", icon!);
  await expect(page.locator("html")).toHaveAttribute("data-check", "same");
});

test("signing out from the workspace menu reaches sign-in once", async ({
  page,
  context,
  baseURL,
}) => {
  await context.addCookies([
    { name: "access_token", value: "blocking-screen-session", url: baseURL! },
  ]);
  mockLangGraphAPI(page);
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: false } }),
  );
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({ json: { providers: [] } }),
  );
  let posts = 0;
  await page.route("**/api/v1/auth/logout", async (route) => {
    posts++;
    await context.clearCookies({ name: "access_token" });
    await route.fulfill({ status: 204 });
  });
  await page.goto("/workspace/chats/new");
  await page.locator("textarea[name='message']").fill("Unsent note");
  const manifest = page.locator('head link[rel="manifest"]');
  const touch = page.locator('head link[rel="apple-touch-icon"]');
  await expect(manifest).toHaveCount(1);
  const icon = await touch.getAttribute("href");
  if ((page.viewportSize()?.width ?? 1280) < 1024) {
    await page.locator("[data-sidebar='trigger']:visible").first().click();
  }
  await page.getByRole("button", { name: /Settings and more/ }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByText("You signed out.")).toBeVisible();
  await expect(page).toHaveURL(/\/login$/);
  await expect(manifest).toHaveCount(1);
  await expect(touch).toHaveAttribute("href", icon!);
  await expect(page.locator("textarea[name='message']")).toHaveCount(0);
  expect(posts).toBe(1);
});
