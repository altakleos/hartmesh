import { randomUUID } from "node:crypto";

import { expect, test, type APIRequestContext } from "@playwright/test";

const app = `http://localhost:${process.env.E2E_SIGN_IN_COLD_FRONTEND_PORT ?? "3023"}`;
const gateway = `http://127.0.0.1:${process.env.E2E_SIGN_IN_COLD_GATEWAY_PORT ?? "3022"}`;
const title = "North Coast Inventory and Planning Group";

async function reserveGateway(
  request: APIRequestContext,
  state: "online" | "offline",
) {
  const lane = randomUUID();
  const setGateway = (next: string) =>
    request.post(`${gateway}/__test/auth-outage?lane=${lane}&state=${next}`);
  await expect
    .poll(async () => (await setGateway(state)).status(), { timeout: 20_000 })
    .toBe(204);
  return {
    online: async () => expect((await setGateway("online")).status()).toBe(204),
    release: async () =>
      expect((await setGateway("release")).status()).toBe(204),
  };
}

test("cold sign-in stays unnamed during a server outage and recovers automatically", async ({
  page,
  request,
}) => {
  const { online, release } = await reserveGateway(request, "offline");
  try {
    // The shared Next build embeds the ordinary fixture's rewrite target.
    // Use the cold fixture for browser health reads as well as SSR.
    await page.route(
      /\/api\/v1\/auth\/(setup-status|providers)$/,
      async (route) => {
        try {
          await route.fulfill({
            response: await request.get(
              `${gateway}${new URL(route.request().url()).pathname}`,
              { timeout: 1000 },
            ),
          });
        } catch {
          await route.abort("connectionfailed");
        }
      },
    );
    await page.goto(`${app}/login?signed_out=1&error=sso_failed`);
    const heading = page.getByRole("heading", {
      name: "The server cannot be reached.",
    });
    await expect(heading).toBeVisible();
    await expect(
      page.getByText(
        "You cannot sign in until the server answers. This page tries again by itself every few seconds.",
      ),
    ).toBeVisible();
    await expect(page.getByText(/Trying again in \d+ seconds/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Try now" })).toBeEnabled();
    await expect(page.locator("main img, main input")).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /Sign in|Continue/ }),
    ).toHaveCount(0);
    await expect(page.locator("main")).not.toContainText(
      /HartMesh|North Coast/,
    );
    await expect(page).not.toHaveTitle(/HartMesh|North Coast/);
    expect(
      await page
        .locator("main section")
        .evaluate((section) => section.firstElementChild?.tagName),
    ).toBe("H1");

    await online();
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible({
      timeout: 15_000,
    });
    await expect(
      page.locator("main").getByText(title, { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Continue with Work Account" }),
    ).toBeVisible();
    await expect(page.getByText("You signed out.")).toBeVisible();
    await expect(page.locator("main").getByRole("alert")).toHaveText(
      "Sign-in did not finish. Try again.",
    );
  } finally {
    await release();
  }
});

test("a signed-in cold visit uses the same unnamed outage heading", async ({
  context,
  page,
  request,
}) => {
  const { release } = await reserveGateway(request, "offline");
  try {
    await context.addCookies([
      { name: "access_token", value: "blocking-screen-session", url: app },
    ]);
    await page.goto(`${app}/workspace/chats/new`);
    await expect(
      page.getByRole("heading", { name: "The server cannot be reached." }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Try now" })).toBeEnabled();
    await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
    await expect(page.locator("main")).not.toContainText(
      /HartMesh|North Coast/,
    );
    await expect(page).not.toHaveTitle(/HartMesh|North Coast/);
  } finally {
    await release();
  }
});

for (const [label, [width, height]] of Object.entries({
  thin: [320, 640],
  phone: [360, 640],
  widePhone: [375, 640],
  short: [360, 480],
  tablet: [768, 800],
  desktop: [1280, 800],
} as const)) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`long names and controls fit ${label} in ${colorScheme}`, async ({
      page,
      isMobile,
      request,
    }) => {
      const { release } = await reserveGateway(request, "online");
      try {
        await page.setViewportSize({ width, height });
        await page.emulateMedia({ colorScheme });
        await page.addInitScript(
          (theme) => localStorage.setItem("theme", theme),
          colorScheme,
        );
        await page.route("**/api/v1/auth/setup-status", (route) =>
          route.fulfill({
            json: {
              needs_setup: false,
              sign_on_only: false,
              registration_enabled: false,
            },
          }),
        );
        await page.route("**/api/v1/auth/providers", (route) =>
          route.fulfill({
            json: {
              providers: [
                {
                  id: "company",
                  type: "oidc",
                  display_name: "Company Sign-in for North Desk",
                },
              ],
            },
          }),
        );
        await page.goto(`${app}/login?error=sso_access_off`);
        await expect(
          page.locator("main").getByText(title, { exact: true }),
        ).toBeVisible();
        await expect(page.locator("main").getByRole("alert")).toBeVisible();
        await expect(
          page.getByRole("button", { name: /Continue with Company/ }),
        ).toBeVisible();
        await expect(page.locator("html")).toHaveClass(new RegExp(colorScheme));
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth),
        ).toBe(width);
        const target = isMobile || width < 768 ? 44 : 36;
        const controls = page.locator(
          "main input:not([type=checkbox]), main button",
        );
        for (const control of await controls.all()) {
          const bounds = await control.boundingBox();
          if (!bounds) throw new Error("The control is missing its bounds");
          expect(bounds.height).toBeGreaterThanOrEqual(target);
          expect(bounds.x).toBeGreaterThanOrEqual(0);
          expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
          await control.scrollIntoViewIfNeeded();
          expect(
            await control.evaluate((node) => {
              const { x, y, width, height } = node.getBoundingClientRect();
              return node.contains(
                document.elementFromPoint(x + width / 2, y + height / 2),
              );
            }),
          ).toBe(true);
        }
        const remember = page.getByRole("checkbox");
        expect((await remember.boundingBox())?.height).toBe(24);
        const label = page.locator("label").filter({ has: remember });
        await expect(remember).toBeChecked();
        const labelBounds = await label.boundingBox();
        if (!labelBounds)
          throw new Error("The checkbox label is missing its bounds");
        expect(labelBounds.height).toBeGreaterThanOrEqual(target);
        await label.click({
          position: { x: labelBounds.width - 2, y: labelBounds.height / 2 },
        });
        await expect(remember).not.toBeChecked();
      } finally {
        await release();
      }
    });
  }
}
