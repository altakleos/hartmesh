import { expect, test } from "@playwright/test";

const workspace = "/workspace/chats/new";
const cookieNames = [
  "access_token",
  "csrf_token",
  "deerflow_session_persistent",
];
const gatewayLogout = "/api/v1/auth/logout";

for (const mode of ["error", "no answer"] as const) {
  test(`Sign out clears the browser session when the Gateway gives ${mode}`, async ({
    page,
    context,
    baseURL,
  }) => {
    const session =
      mode === "error" ? "offline-logout-session" : "stalled-logout-session";
    await context.addCookies(
      cookieNames.map((name) => ({
        name,
        value: name === "access_token" ? session : "synthetic",
        url: baseURL!,
        httpOnly: name !== "csrf_token",
        sameSite: name === "csrf_token" ? "Strict" : "Lax",
      })),
    );
    await page.goto(workspace);
    await expect(
      page.getByRole("heading", { name: /cannot reach its server/ }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Try now" })).toBeVisible();

    const upstream = { requested: false, status: null as number | null };
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === gatewayLogout)
        upstream.requested = true;
    });
    page.on("response", (response) => {
      if (new URL(response.url()).pathname === gatewayLogout)
        upstream.status = response.status();
    });
    const loginRequest = page.waitForRequest(
      (request) =>
        request.isNavigationRequest() &&
        new URL(request.url()).pathname === "/login",
    );
    await page.getByRole("button", { name: "Sign out", exact: true }).click();
    await expect
      .poll(
        async () => ({
          path: new URL(page.url()).pathname,
          remainingCookies: (await context.cookies())
            .map(({ name }) => name)
            .filter((name) => cookieNames.includes(name)),
          upstream: { ...upstream },
        }),
        { timeout: 7000 },
      )
      .toEqual({
        path: "/login",
        remainingCookies: [],
        upstream: { requested: false, status: null },
      });
    const request = await loginRequest;
    expect(new URL(request.url()).searchParams.get("signed_out")).toBe("1");
    const cookieHeader = await request.headerValue("cookie");
    for (const name of cookieNames)
      expect(cookieHeader ?? "").not.toContain(`${name}=`);
    await page.goto(workspace);
    await expect(page).toHaveURL(/\/login(?:\?|$)/);
    await expect(
      page.getByText("Loading workspace", { exact: true }),
    ).toHaveCount(0);
  });
}

test("local logout rejects GET and cross-origin posts", async ({ context }) => {
  const path = "/auth/logout-local";
  const get = await context.request.get(path, { maxRedirects: 0 });
  expect(get.status()).toBe(405);
  const crossOrigin = await context.request.post(path, {
    headers: { Origin: "https://example.test", "Sec-Fetch-Site": "cross-site" },
    maxRedirects: 0,
  });
  expect(crossOrigin.status()).toBe(403);
  expect(
    crossOrigin
      .headersArray()
      .filter(({ name }) => name.toLowerCase() === "set-cookie"),
  ).toEqual([]);
});

test("local logout expires all session cookies behind HTTPS ingress", async ({
  context,
  baseURL,
}) => {
  const origin = new URL(baseURL!);
  origin.protocol = "https:";
  const response = await context.request.post("/auth/logout-local", {
    headers: {
      Origin: origin.origin,
      "Sec-Fetch-Site": "same-origin",
      "X-Forwarded-Proto": "https",
    },
    maxRedirects: 0,
  });
  expect(response.status()).toBe(303);
  expect(response.headers().location).toBe("/login?signed_out=1");
  const expired = response
    .headersArray()
    .filter(({ name }) => name.toLowerCase() === "set-cookie")
    .map(({ value }) => value);
  expect(expired).toHaveLength(cookieNames.length);
  for (const name of cookieNames) {
    const cookie = expired.find((value) => value.startsWith(`${name}=`));
    expect(cookie).toContain("Path=/");
    expect(cookie).toContain("Max-Age=0");
    expect(cookie).toContain("Secure");
  }
});

for (const theme of ["light", "dark"]) {
  test(`the initial outage retries and restores the requested page in ${theme}`, async ({
    page,
    context,
    baseURL,
  }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await context.addCookies([
      { name: "access_token", value: "offline-logout-session", url: baseURL! },
    ]);
    await page.addInitScript(
      (choice) => localStorage.setItem("theme", choice),
      theme,
    );
    let healthy = false;
    await page.route("**/api/v1/auth/me", async (route) => {
      return route.fulfill(
        healthy
          ? {
              json: {
                id: "reader",
                email: "reader@example.com",
                system_role: "user",
                needs_setup: false,
              },
            }
          : { status: 503, json: {} },
      );
    });
    await page.goto(workspace);
    await expect(
      page.getByRole("heading", { name: "HartMesh cannot reach its server." }),
    ).toBeVisible();
    await expect(page.locator("html")).toHaveClass(
      new RegExp(`\\b${theme}\\b`),
    );
    const countdown = page.getByText(/Last tried at .* Trying again in/);
    await expect(countdown).toBeVisible();
    await expect(countdown).not.toHaveText(await countdown.innerText());
    await expect(page.getByRole("button", { name: "Try now" })).toBeEnabled();
    healthy = true;
    const retry = page.waitForRequest("**/api/v1/auth/me");
    await page.getByRole("button", { name: "Try now" }).click();
    await retry;
    await expect(
      page.getByRole("button", { name: "Open the menu" }),
    ).toBeVisible();
    await expect(page).toHaveURL(/\/workspace\/chats\/new/);
  });
}
