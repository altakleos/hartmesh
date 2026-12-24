import { expect, test, type Page } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";

const signIn = { id: "company", display_name: "Work Account", type: "oidc" };
const needServer =
  "You cannot sign in until the server answers. This page tries again by itself every few seconds.";
const help = "Trouble signing in? Ask an administrator at your company.";

async function configureLogin(
  page: Page,
  { only = true, providers = [signIn] } = {},
) {
  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({
      json: {
        sign_on_only: only,
        needs_setup: false,
        registration_enabled: false,
      },
    }),
  );
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({ json: { providers } }),
  );
}

test(
  "only offers the company account and uses the provider label",
  { tag: "@sign-in-webkit" },
  async ({ page }) => {
    await configureLogin(page);
    await page.goto("/login");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await expect(page.getByText("HartMesh", { exact: true })).toBeVisible();
    await expect(page.getByText("Use your company account.")).toBeVisible();
    await expect(page.getByText(help)).toBeVisible();
    const button = page.getByRole("button", {
      name: "Continue with Work Account",
    });
    await expect(button).toBeEnabled();
    await expect(
      page.locator("input, canvas, main [class*='backdrop-blur']"),
    ).toHaveCount(0);
    await expect(page.getByText("Back to home", { exact: false })).toHaveCount(
      0,
    );

    await page.route("**/api/v1/auth/oauth/company?**", (route) =>
      route.fulfill({ status: 204 }),
    );
    const openingRequest = page.waitForRequest(
      "**/api/v1/auth/oauth/company?**",
    );
    const openingState = await button.evaluate((node: HTMLButtonElement) => {
      node.click();
      return { text: node.textContent, disabled: node.disabled };
    });
    expect(openingState).toEqual({
      text: "Opening Work Account…",
      disabled: true,
    });
    const destination = new URL((await openingRequest).url());
    expect(destination.searchParams.get("next")).toBe("/workspace");
    expect(destination.searchParams.get("remember_me")).toBe("true");

    await configureLogin(page, {
      providers: [{ ...signIn, display_name: "" }],
    });
    await page.goto("/login");
    await expect(
      page.getByRole("button", { name: "Continue", exact: true }),
    ).toBeVisible();
  },
);

for (const [code, [copy, removeHelp]] of Object.entries({
  sso_failed: ["Sign-in did not finish. Try again.", false],
  sso_cancelled: ["Sign-in did not finish. Try again.", false],
  unknown: ["Sign-in did not finish. Try again.", false],
  sso_access_off: [
    "Your access to HartMesh is turned off. Ask an administrator at your company if you need it back.",
    true,
  ],
  sso_no_access: [
    "You have no access to HartMesh. Ask an administrator at your company.",
    true,
  ],
  no_seats_left: [
    "Every seat at your company is taken, so a new account cannot sign in. Ask an administrator at your company.",
    true,
  ],
  sso_email_unusable: [
    "Your company account did not give HartMesh an email address it can use. Ask an administrator at your company.",
    true,
  ],
  sso_email_taken: [
    "That email address already belongs to another account here. Ask an administrator at your company.",
    true,
  ],
  sso_account_exists: [
    "That email address already belongs to another account here. Ask an administrator at your company.",
    true,
  ],
  sso_not_allowed: [
    "This account cannot sign in with the company account. Ask an administrator at your company.",
    true,
  ],
} as const)) {
  test(`announces the company refusal for ${code}`, async ({ page }) => {
    await configureLogin(page);
    await page.goto(`/login?error=${code}`);
    const alert = page.locator("main").getByRole("alert");
    const button = page.getByRole("button", {
      name: "Continue with Work Account",
    });
    await expect(alert).toHaveText(copy);
    await expect(alert).not.toContainText(
      /organization|SSO|workspace|your administrator/,
    );
    await expect(button).toBeEnabled();
    expect((await alert.boundingBox())!.y).toBeLessThan(
      (await button.boundingBox())!.y,
    );
    await expect(page.getByText(help)).toHaveCount(removeHelp ? 0 : 1);
  });
}

test("explains when the installation offers no sign in", async ({ page }) => {
  await configureLogin(page, { providers: [] });
  await page.goto("/login");
  await expect(page.locator("main").getByRole("alert")).toHaveText(
    "HartMesh has no way to sign you in right now. Ask an administrator at your company.",
  );
  await expect(page.locator("main button, main input")).toHaveCount(0);
});

test("keeps product branding and omits the service provider before sign-in", async ({
  page,
}) => {
  const expectProductBranding = async () => {
    await expect(
      page.getByRole("img", { name: "HartMesh logo" }),
    ).toBeVisible();
    await expect(page.getByText("Example Provider")).toHaveCount(0);
    await expect(
      page.locator(
        '[href*="support.example.test"], img[alt*="Example Provider"]',
      ),
    ).toHaveCount(0);
  };

  await configureLogin(page);
  await page.goto("/login");
  await expect(
    page.getByRole("button", { name: "Continue with Work Account" }),
  ).toBeVisible();
  await expectProductBranding();

  await page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({ json: { needs_setup: true } }),
  );
  await page.goto("/setup");
  await expect(
    page.getByRole("heading", { name: "Create admin account" }),
  ).toBeVisible();
  await expectProductBranding();

  await page.route("**/api/v1/auth/me", async (route) => {
    await new Promise<void>((resolve) => setTimeout(resolve, 2000));
    await route.fulfill({ status: 401, json: {} });
  });
  await page.goto("/auth/callback");
  await expect(
    page.getByRole("heading", { name: "Signing you in..." }),
  ).toBeVisible();
  await expectProductBranding();
});

test(
  "validates the sign-in form and translates password refusals from status and code",
  { tag: "@sign-in-webkit" },
  async ({ page }) => {
    await configureLogin(page, { only: false, providers: [] });
    let answer: number | null = 401;
    const requests: URLSearchParams[] = [];
    await page.route("**/api/v1/auth/login/local", async (route) => {
      requests.push(new URLSearchParams(route.request().postData() ?? ""));
      if (answer === null) return route.abort("connectionfailed");
      await new Promise<void>((resolve) => setTimeout(resolve, 150));
      return route.fulfill({
        status: answer,
        json: {
          detail: {
            code: answer === 401 ? "invalid_credentials" : "unrecognized",
            message: "PRIVATE_SERVER_MESSAGE",
          },
        },
      });
    });
    await page.goto("/login");
    const email = page.getByLabel("Email address");
    const password = page.getByLabel("Password", { exact: true });
    const submit = page.getByRole("button", { name: "Sign in", exact: true });
    for (const field of [email, password])
      await expect(field).not.toHaveAttribute("placeholder");
    await expect(submit).toBeEnabled();
    await submit.click();
    await expect(page.getByText("Type your email address.")).toBeVisible();
    await expect(page.getByText("Type your password.")).toBeVisible();
    await expect(email).toBeFocused();
    expect(requests).toHaveLength(0);

    await email.fill("kelly.lee@example.test");
    await password.fill("fixture-password");
    await page.getByRole("button", { name: "Show", exact: true }).click();
    await expect(password).toHaveAttribute("type", "text");
    await page.getByRole("button", { name: "Hide", exact: true }).click();
    await expect(password).toHaveAttribute("type", "password");

    await page.getByRole("checkbox", { name: /Keep me signed in/ }).uncheck();
    await password.press("Enter");
    await expect(
      page.getByRole("button", { name: "Signing in…" }),
    ).toBeDisabled();
    const alert = page.locator("main").getByRole("alert");
    await expect(alert).toHaveText(
      "That address and password do not match. Check both and try again.",
    );
    await expect(email).toHaveValue("kelly.lee@example.test");
    await expect(password).toHaveValue("");
    await expect(password).toBeFocused();
    const viewport = page.viewportSize();
    if (viewport?.width === 360 && viewport.height === 640) {
      const footer = await page.getByText(help).boundingBox();
      if (!footer) throw new Error("The sign-in help is missing its bounds");
      expect(footer.y + footer.height).toBeLessThanOrEqual(viewport.height);
    }
    expect([...requests[0]!.entries()]).toEqual([
      ["password", "fixture-password"],
      ["remember_me", "false"],
      ["username", "kelly.lee@example.test"],
    ]);

    for (const [status, copy] of [
      [429, "Too many tries. Wait a few minutes, then try again."],
      [503, "HartMesh cannot sign anyone in right now. Try again in a minute."],
      [500, "Sign-in did not finish. Try again."],
      [null, "Sign-in did not finish. Try again."],
    ] as const) {
      answer = status;
      await password.fill("fixture-password");
      await submit.click();
      await expect.poll(() => requests.length).toBeGreaterThan(1);
      await expect(alert).toHaveText(copy);
      await expect(page.getByText("PRIVATE_SERVER_MESSAGE")).toHaveCount(0);
    }
    expect(requests).toHaveLength(5);
  },
);

test("places passwords before the company account choices on a mixed installation", async ({
  page,
}) => {
  await configureLogin(page, { only: false });
  await page.goto("/login");
  const submit = page.getByRole("button", { name: "Sign in", exact: true });
  const divider = page.getByText("Or continue with", { exact: true });
  const company = page.getByRole("button", {
    name: "Continue with Work Account",
  });
  for (const control of [submit, divider, company])
    await expect(control).toBeVisible();
  expect((await submit.boundingBox())!.y).toBeLessThan(
    (await divider.boundingBox())!.y,
  );
  expect((await divider.boundingBox())!.y).toBeLessThan(
    (await company.boundingBox())!.y,
  );
  await expect(page.getByText("Use your company account.")).toHaveCount(0);
});

test("the known-name outage retries and restores the original sign-in notice", async ({
  page,
}) => {
  let available = false;
  await configureLogin(page);
  await page.route("**/api/v1/auth/setup-status", (route) =>
    available
      ? route.fulfill({ json: { sign_on_only: true } })
      : route.abort("connectionfailed"),
  );
  await page.goto("/login?error=sso_failed");
  await expect(
    page.getByRole("heading", { name: "HartMesh cannot reach its server." }),
  ).toBeVisible();
  await expect(page.getByText(needServer)).toBeVisible();
  await expect(page.getByText(/Trying again in \d+ seconds/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Try now" })).toBeEnabled();
  await expect(page.locator("main input")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /Sign in|Continue/ }),
  ).toHaveCount(0);
  available = true;
  await expect(
    page.getByRole("button", { name: "Continue with Work Account" }),
  ).toBeVisible({ timeout: 15_000 });
  await expect(page.locator("main").getByRole("alert")).toHaveText(
    "Sign-in did not finish. Try again.",
  );
});

test("consumes the sign-out notice once and preserves other URL data", async ({
  page,
}) => {
  await configureLogin(page);
  await page.goto("/login?signed_out=1&next=%2Fworkspace");
  await expect(page.getByText("You signed out.")).toBeVisible();
  await expect(page).toHaveURL(/\/login\?next=%2Fworkspace$/);
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Continue with Work Account" }),
  ).toBeVisible();
  await expect(page.getByText("You signed out.")).toHaveCount(0);
});

test("signing in opens the requested Settings section with its URL data", async ({
  context,
  page,
  baseURL,
}) => {
  mockLangGraphAPI(page);
  await configureLogin(page, { only: false, providers: [] });
  await page.route("**/api/v1/auth/login/local", async (route) => {
    await context.addCookies([
      { name: "access_token", value: "blocking-screen-session", url: baseURL! },
    ]);
    await route.fulfill({ json: {} });
  });
  const address = "/workspace/chats/new?settings=account";
  await page.goto(address);
  await expect(page).toHaveURL(/\/login\?next=/);
  expect(new URL(page.url()).searchParams.get("next")).toBe(address);
  await page.getByLabel("Email address").fill("member@example.test");
  await page.getByLabel("Password", { exact: true }).fill("fixture-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(address);
  await expect(
    page.getByRole("dialog").getByRole("heading", { name: "Account" }),
  ).toBeVisible();
});

test("the password form follows reading order with the keyboard", async ({
  page,
}) => {
  await configureLogin(page, { only: false, providers: [] });
  await page.goto("/login");
  const email = page.getByLabel("Email address");
  const password = page.getByLabel("Password", { exact: true });
  await expect(email).toBeVisible();
  const order = [
    page.getByRole("link", { name: "Skip to the content" }),
    email,
    password,
    page.getByRole("button", { name: "Show", exact: true }),
    page.getByRole("checkbox", { name: /Keep me signed in/ }),
    page.getByRole("button", { name: "Sign in", exact: true }),
  ];
  for (const field of order) {
    await page.keyboard.press("Tab");
    await expect(field).toBeFocused();
  }
  await page.keyboard.press("Enter");
  await expect(email).toBeFocused();
  await expect(page.locator("main").getByRole("alert")).toHaveText([
    "Type your email address.",
    "Type your password.",
  ]);
});

test("signing out from Account shows the notice once", async ({
  context,
  page,
  baseURL,
}) => {
  await context.addCookies([
    { name: "access_token", value: "blocking-screen-session", url: baseURL! },
  ]);
  mockLangGraphAPI(page);
  await configureLogin(page);
  await page.route("**/api/v1/auth/logout", async (route) => {
    await context.clearCookies({ name: "access_token" });
    await route.fulfill({ status: 204 });
  });
  await page.goto("/workspace/chats/new?settings=account");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Sign out", exact: true })
    .click();
  await expect(page.getByText("You signed out.")).toBeVisible();
  await expect(page).toHaveURL(/\/login$/);
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Continue with Work Account" }),
  ).toBeVisible();
  await expect(page.getByText("You signed out.")).toHaveCount(0);
});

const reasons = {
  "en-US": {
    button: "Continue with Work Account",
    account_disabled:
      "Your access to HartMesh is turned off. Ask an administrator at your company if you need it back.",
    sso_wrong_account:
      "This account has no access to HartMesh. Press the button again and choose your work account. If you did, ask an administrator at your company.",
  },
  "zh-CN": {
    button: "使用 Work Account 继续",
    account_disabled:
      "你使用 HartMesh 的权限已被关闭。 如需恢复，请联系你所在公司的管理员。",
    sso_wrong_account:
      "此账号没有使用 HartMesh 的权限。 请再次点击按钮并选择你的工作账号。如果已经选择了工作账号，请联系你所在公司的管理员。",
  },
};

for (const [locale, copy] of Object.entries(reasons)) {
  for (const code of ["account_disabled", "sso_wrong_account"] as const) {
    test(
      `says why somebody cannot get in: ${code} in ${locale}`,
      { tag: "@sign-in-webkit" },
      async ({ page, context, baseURL }) => {
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await configureLogin(page);
        await page.route("**/api/v1/auth/oauth/company?**", (route) =>
          route.fulfill({ status: 204 }),
        );
        const button = page.getByRole("button", { name: copy.button });
        for (const width of [360, 768, 1280]) {
          await page.setViewportSize({ width, height: 800 });
          await page.goto(`/login?error=${code}`);
          await expect(page.locator("main").getByRole("alert")).toHaveText(
            copy[code],
          );
          await expect(button).toBeInViewport();
          expect(
            await page.evaluate(
              () =>
                document.documentElement.scrollWidth -
                document.documentElement.clientWidth,
            ),
          ).toBe(0);
        }
        const openingRequest = page.waitForRequest(
          "**/api/v1/auth/oauth/company?**",
        );
        // Not ``button.click()``: it waits for a navigation the 204 never commits.
        await button.evaluate((node: HTMLButtonElement) => node.click());
        const asked = new URL((await openingRequest).url()).searchParams;
        expect(asked.get("prompt")).toBe(
          code === "sso_wrong_account" ? "select_account" : null,
        );
      },
    );
  }
}

const linkWords = {
  "en-US": {
    forgot: "Forgot your password? Ask an administrator for a new link.",
    why: "You were signed out because a new link was made for you. Use the new link to choose a password.",
  },
  "zh-CN": {
    forgot: "忘记密码？请联系管理员获取新链接。",
    why: "已为你生成新链接，因此你已被退出登录。 请使用新链接设置密码。",
  },
};
const withLinks = (page: Page) =>
  page.route("**/api/v1/auth/setup-status", (route) =>
    route.fulfill({
      json: {
        needs_setup: false,
        registration_enabled: false,
        password_links: true,
      },
    }),
  );

for (const [locale, copy] of Object.entries(linkWords)) {
  test(
    `speaks of links while administrators can make them (${locale})`,
    { tag: "@sign-in-webkit" },
    async ({ page, context, baseURL }, testInfo) => {
      await context.addCookies([
        { name: "locale", value: locale, url: baseURL! },
      ]);
      await configureLogin(page, { only: false, providers: [] });
      await withLinks(page);
      const pictures = process.env.OWN_LINKS_PICTURES;
      for (const [name, query] of [
        ["48-sign-in", ""],
        ["42-signed-out-link", "?error=new_link"],
        ["42-signed-out-link-dark", "?error=new_link"],
      ] as const) {
        const dark = name.endsWith("dark");
        await page.addInitScript(
          (theme) => localStorage.setItem("theme", theme),
          dark ? "dark" : "light",
        );
        for (const [look, width, zoom] of [
          ["narrow-200", 320, 2],
          ["phone", 360, 1],
          ["tablet", 744, 1],
          ["desk", 1280, 1],
        ] as const) {
          await page.setViewportSize({ width, height: 800 });
          await page.goto(`/login${query}`);
          await page.addStyleTag({
            content: `html { font-size: ${zoom * 100}% }`,
          });
          const reason = page.locator("main").getByRole("alert");
          if (query) await expect(reason).toHaveText(copy.why);
          else await expect(page.getByText(copy.forgot)).toBeVisible();
          // Another link would end the one the notice speaks of.
          await expect(page.getByText(copy.forgot)).toHaveCount(query ? 0 : 1);
          await expect(page.locator("html")).toHaveClass(
            dark ? /\bdark\b/ : /\blight\b/,
          );
          await expect(reason).toHaveCount(query ? 1 : 0);
          expect(
            await page.evaluate(
              () => document.documentElement.scrollWidth - innerWidth,
            ),
          ).toBeLessThanOrEqual(0);
          if (pictures)
            await page.screenshot({
              path: `${pictures}/${name}-${look}-${locale}-${testInfo.project.name}.png`,
            });
        }
      }
    },
  );
}

test(
  "an open page leaves for the sign-in page and says that a new link was made",
  { tag: "@sign-in-webkit" },
  async ({ page, context, baseURL }) => {
    await context.addCookies([
      { name: "access_token", value: "blocking-screen-session", url: baseURL! },
    ]);
    mockLangGraphAPI(page, { threads: [] });
    await configureLogin(page, { only: false, providers: [] });
    await withLinks(page);
    // The page listens once it asks for something by itself.
    const awake = page.waitForResponse("**/api/features");
    await page.goto("/workspace/chats/new");
    await awake;
    await page.route("**/api/v1/auth/me", async (route) => {
      await context.clearCookies({ name: "access_token" });
      await route.fulfill({
        status: 401,
        json: { detail: { code: "new_link", message: "INTERNAL" } },
      });
    });
    await page.evaluate(() =>
      document.dispatchEvent(new Event("visibilitychange")),
    );
    await expect(page).toHaveURL(
      /\/login\?next=%2Fworkspace%2Fchats%2Fnew&error=new_link$/,
    );
    await expect(page.locator("main").getByRole("alert")).toHaveText(
      linkWords["en-US"].why,
    );
  },
);
