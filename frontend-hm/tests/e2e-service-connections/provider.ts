import { type APIRequestContext, expect, type Page } from "@playwright/test";

export const fixtureURL = `http://127.0.0.1:${process.env.CONNECTION_FIXTURE_PORT ?? "3913"}`;

export async function routeApproval(
  page: Page,
  request: APIRequestContext,
  baseURL: string,
) {
  const providers = (await (
    await request.get(fixtureURL + "/fixture")
  ).json()) as Record<string, number>;
  await page.route("https://*.provider.test/**", async (route) => {
    const target = new URL(route.request().url());
    const port = providers[target.hostname];
    expect(port).toBeDefined();
    expect(target.pathname).toBe("/authorize");
    const approved = await request.get(
      `http://127.0.0.1:${port}${target.pathname}${target.search}`,
      { maxRedirects: 0 },
    );
    expect(approved.status()).toBe(302);
    const callback = new URL(approved.headers().location!);
    expect(callback.origin).toBe("https://workspace.example");
    await route.fulfill({
      status: 302,
      headers: { location: baseURL + callback.pathname + callback.search },
    });
  });
}
