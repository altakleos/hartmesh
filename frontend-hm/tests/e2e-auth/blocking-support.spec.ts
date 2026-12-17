import { expect, test, type Locator, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import { mockLangGraphAPI } from "../e2e/utils/mock-api";

test.use({ viewport: { width: 360, height: 640 } });

const hasProvider = process.env.E2E_CONFIGURED_PRODUCT_IDENTITY !== "0";

function featuresFor(administrator: boolean) {
  return {
    branding: {
      provider:
        administrator && hasProvider
          ? {
              display_name: "Example Provider",
              support_url: "https://support.example.test/",
            }
          : { display_name: null, support_url: null },
    },
  };
}
async function expectNoSupport(page: Page) {
  await expect(supportLink(page)).toHaveCount(0);
  await expect(
    page.getByText(
      /Example Provider|Service and support:|Reference for support:/,
    ),
  ).toHaveCount(0);
  await expect(
    page.locator('a[href="https://support.example.test/"]'),
  ).toHaveCount(0);
}

async function checkSession(page: Page, status: 401 | 503, attempts: number) {
  let checks = 0;
  await page.route("**/api/v1/auth/me", (route) => {
    checks += 1;
    return route.fulfill({ status, json: {} });
  });
  await expect
    .poll(
      async () => {
        if (checks === 0) {
          await page.evaluate(() => window.dispatchEvent(new Event("offline")));
        }
        return checks;
      },
      { timeout: 15_000 },
    )
    .toBeGreaterThanOrEqual(attempts);
}

function supportLink(page: Page) {
  return page.getByRole("link", {
    name: "Example Provider support",
    exact: true,
  });
}

async function expectSupport(page: Page) {
  const link = supportLink(page);
  await expect(link).toHaveCount(1);
  await expect(link.locator("img")).toHaveCount(0);
  await expect(link).toBeVisible();
  await expect(link).toHaveText("Service and support: Example Provider");
  await expect(link).toHaveAttribute("href", "https://support.example.test/");
  return link;
}

async function expectBrandingFits(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(360);
  const marks = [
    supportLink(page),
    page.getByRole("img", { name: "HartMesh logo", exact: true }),
  ];
  for (const mark of marks) {
    if (!(await mark.count())) continue;
    const overlaps = await mark.evaluate((element) => {
      const box = element.getBoundingClientRect();
      return Array.from(
        document.querySelectorAll("h1,h2,p,label,span,input,button,a,img"),
      )
        .filter((item) => {
          if (item.contains(element) || element.contains(item)) return false;
          if (item.matches(".workspace-skip-link:not(:focus)")) return false;
          const style = getComputedStyle(item);
          if (style.display === "none" || style.visibility === "hidden")
            return false;
          const other = item.getBoundingClientRect();
          return (
            other.width > 0 &&
            other.height > 0 &&
            other.left < box.right &&
            other.right > box.left &&
            other.top < box.bottom &&
            other.bottom > box.top
          );
        })
        .map(
          (item) =>
            item.getAttribute("aria-label") ??
            item.textContent?.trim() ??
            item.tagName,
        );
    });
    expect(overlaps).toEqual([]);
  }
}

async function keyboardFocus(page: Page, control: Locator) {
  for (let attempt = 0; attempt < 60; attempt++) {
    await page.keyboard.press("Tab");
    if (await control.evaluate((element) => element === document.activeElement))
      break;
  }
  await expect(control).toBeFocused();
  expect(
    await control.evaluate((element) => {
      const style = getComputedStyle(element);
      return (
        element.matches(":focus-visible") &&
        (style.outlineStyle !== "none" || style.boxShadow !== "none")
      );
    }),
  ).toBe(true);
}

test("sign-in errors and setup keep the product mark and omit service support", async ({
  page,
}) => {
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({ json: { providers: [] } }),
  );
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: false } }),
  );
  await page.goto("/login?error=no_seats_left");
  await expect(page.locator("main").getByRole("alert")).toBeVisible();
  const productLogo = page.getByRole("img", { name: "HartMesh logo" });
  if (hasProvider) {
    await expect(productLogo).toBeVisible();
  } else {
    await expect(productLogo).toHaveCount(0);
    await expect(
      page.locator("main").getByText("HartMesh", { exact: true }),
    ).toBeVisible();
  }
  await expect(supportLink(page)).toHaveCount(0);
  await expect(page.getByText("Example Provider")).toHaveCount(0);
  await expectBrandingFits(page);

  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: true } }),
  );
  await page.goto("/setup");
  await expect(
    page.getByRole("button", { name: "Create Admin Account" }),
  ).toBeVisible();
  await expect(supportLink(page)).toHaveCount(0);
  await expect(page.getByText("Example Provider")).toHaveCount(0);
  if (hasProvider) {
    await expect(productLogo).toBeVisible();
  } else {
    await expect(productLogo).toHaveCount(0);
    await expect(
      page.locator("main").getByText("HartMesh", { exact: true }),
    ).toBeVisible();
  }
  await expectBrandingFits(page);
});

test("an unreadable session shows the outage and retry without service support", async ({
  page,
  context,
  baseURL,
}) => {
  await context.addCookies([
    { name: "access_token", value: "unreadable-session", url: baseURL! },
  ]);
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await page.goto("/workspace/chats/new");
  await expect(
    page.getByRole("heading", { name: /cannot reach its server/ }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Try now" })).toBeVisible();
  await expectNoSupport(page);
  await expectBrandingFits(page);
  await keyboardFocus(page, page.getByRole("button", { name: "Try now" }));
});

test("About shows the configured support row only to administrators", async ({
  page,
  context,
  baseURL,
}) => {
  await context.addCookies([
    { name: "access_token", value: "blocking-screen-session", url: baseURL! },
  ]);
  let administrator = false;
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      get branding() {
        return featuresFor(administrator).branding;
      },
    },
  });
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: administrator ? "administrator" : "default",
        email: administrator
          ? "administrator@example.test"
          : "member@example.test",
        system_role: administrator ? "admin" : "user",
      },
    }),
  );
  await page.goto("/workspace/chats/new?settings=about");
  const dialog = page.getByRole("dialog", { name: "About", exact: true });
  await expect(
    dialog.getByText("If something is wrong or missing, ask an administrator."),
  ).toBeVisible();
  const support = dialog.getByRole("link", {
    name: "Opens Example Provider's support page",
    exact: true,
  });
  await expect(support).toHaveCount(0);
  await expect(dialog.getByText(/Example Provider/)).toHaveCount(0);

  administrator = true;
  await context.addCookies([
    {
      name: "access_token",
      value: "administrator-screen-session",
      url: baseURL!,
    },
  ]);
  await page.goto("/workspace/chats/new?settings=about");
  if (!hasProvider) {
    await expect(
      dialog.getByText(enUS.settings.about.unnamedProviderVersionHint),
    ).toBeVisible();
    await expectNoSupport(page);
    return;
  }
  await expect(
    dialog.getByText("Provided to your company by Example Provider."),
  ).toBeVisible();
  await expect(support).toHaveCount(1);
  await expect(support).toBeVisible();
  await expect(support).toHaveText("Service and support");
  await expect(support).toHaveAttribute(
    "href",
    "https://support.example.test/",
  );
  await expect(support).toHaveAttribute("referrerpolicy", "no-referrer");
});

for (const path of ["/missing-page", "/workspace/missing-page"]) {
  test(`an unknown address at ${path} keeps a way to the start without service support`, async ({
    page,
  }) => {
    await page.goto(path);
    await expect(page.getByRole("heading")).toHaveCount(1);
    await expect(page.getByText("HartMesh", { exact: true })).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "This address does not open a page." }),
    ).toBeVisible();
    await expect(page).toHaveTitle("Page not found");
    await expectNoSupport(page);
    const home = page.getByRole("link", {
      name: "Go to the start",
      exact: true,
    });
    await expect(home).toHaveAttribute("href", "/");
    await expectBrandingFits(page);
    await keyboardFocus(page, home);
  });
}

for (const role of ["admin", "user"] as const) {
  test(`a workspace rendering error keeps the product name and retry for ${role}`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.addCookies([
      {
        name: "access_token",
        value:
          role === "admin"
            ? "administrator-screen-session"
            : "blocking-screen-session",
        url: baseURL!,
      },
    ]);
    mockLangGraphAPI(page, {
      threads: [],
      features: featuresFor(role === "admin"),
    });
    // The damaged response reaches the schedule list's render.
    await page.route("**/api/scheduled-tasks", (route) =>
      route.fulfill({ json: {} }),
    );
    await page.goto("/workspace/scheduled-tasks");
    await expect(page.getByText("This page could not load.")).toBeVisible();
    await expect(page.getByRole("heading")).toHaveCount(1);
    await expect(page.getByRole("heading", { name: "HartMesh" })).toBeVisible();
    if (role === "admin" && hasProvider) {
      const support = await expectSupport(page);
      await keyboardFocus(page, support);
    } else {
      await expectNoSupport(page);
    }
    await expectBrandingFits(page);
    await keyboardFocus(
      page,
      page.getByRole("button", { name: "Try again", exact: true }),
    );
  });

  test(`an outage after the session was read respects service support visibility for ${role}`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.addCookies([
      {
        name: "access_token",
        value:
          role === "admin"
            ? "administrator-screen-session"
            : "blocking-screen-session",
        url: baseURL!,
      },
    ]);
    mockLangGraphAPI(page, {
      threads: [],
      features: featuresFor(role === "admin"),
    });
    await page.goto("/workspace/chats/new");
    await expect(page.getByRole("textbox", { name: "Message" })).toBeVisible();
    await checkSession(page, 503, 2);
    await expect(
      page.getByText(enUS.workspace.connectionUnreachable),
    ).toBeVisible();
    if (role === "admin" && hasProvider) {
      await context.route("https://support.example.test/", (route) =>
        route.fulfill({ body: "Support" }),
      );
      const support = await expectSupport(page);
      const [popup] = await Promise.all([
        page.waitForEvent("popup"),
        support.click(),
      ]);
      await expect(popup).toHaveURL("https://support.example.test/");
      await popup.close();
    } else {
      await expectNoSupport(page);
    }
    await expectBrandingFits(page);
  });
}

test("a workspace waiting for a new session has no service support after six seconds", async ({
  page,
  context,
  baseURL,
}) => {
  await context.addCookies([
    {
      name: "access_token",
      value: "administrator-screen-session",
      url: baseURL!,
    },
  ]);
  mockLangGraphAPI(page, { threads: [] });
  await page.goto("/workspace/chats/new");
  await expect(page.getByRole("textbox", { name: "Message" })).toBeVisible();
  let endWait!: () => void;
  const redirectHeld = new Promise<void>((resolve) => {
    endWait = resolve;
  });
  await page.route("**/login?next=**", async (route) => {
    await redirectHeld;
    await route.abort();
  });
  try {
    await checkSession(page, 401, 1);
    const loading = page
      .getByRole("status")
      .filter({ hasText: "Loading workspace" });
    await expect(loading).toBeVisible();
    await page.waitForTimeout(6100);
    await expect(loading).toBeVisible();
    await expectNoSupport(page);
  } finally {
    endWait();
  }
});

test("an unbroken support name wraps inside the connection notice", async ({
  page,
  context,
  baseURL,
}) => {
  await context.addCookies([
    {
      name: "access_token",
      value: "administrator-screen-session",
      url: baseURL!,
    },
  ]);
  const name = "W".repeat(40);
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      branding: {
        provider: {
          display_name: name,
          support_url: "https://support.example.test/",
        },
      },
    },
  });
  await page.goto("/workspace/chats/new");
  await expect(page.getByRole("textbox", { name: "Message" })).toBeVisible();
  await checkSession(page, 503, 2);
  const support = page.getByRole("link", { name: name + " support" });
  await expect(support).toBeVisible();
  await expectBrandingFits(page);
  expect(await support.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(
    true,
  );
});
