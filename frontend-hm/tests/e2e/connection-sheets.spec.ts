import { expect, test, type Page } from "@playwright/test";

import type {
  Connection,
  Connections,
  ServiceView,
} from "../../src/core/connections/types";

import { mockLangGraphAPI } from "./utils/mock-api";

const settingsPath = "/workspace/chats/new?settings=connections";
const serviceURL = "https://accounts.example.com/authorize";
const sampleLogo =
  '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><rect x="3" y="6" width="18" height="12" rx="3" fill="#104d82"/><path d="m4 7 8 6 8-6" fill="none" stroke="#fff"/></svg>';
const connected: Connection = {
  state: "connected",
  state_reason: null,
  account_label: null,
  connected_by: null,
  connected_at: "2026-12-03T12:00:00Z",
  method: "sign-in",
  can_cancel_at_service: true,
  agent_count: null,
};
const names = [
  "Mail",
  "Calendar",
  "Notes",
  "CRM",
  "Board",
  "Desk",
  "Pay",
  "Reach",
];

function services(): ServiceView[] {
  return names.map((name, index) => ({
    service_id: "sample-" + name.toLowerCase(),
    name: "Sample " + name,
    icon: name === "Mail" ? "sample-mail" : null,
    description: {
      en: `Read and organize records in Sample ${name}.`,
      zh: "读取和整理记录。",
    },
    category: index <= 1 ? "mail-and-calendar" : "documents",
    status: index < 7 ? "on" : "off",
    offered: { personal: "sign-in", company: "sign-in" },
    limited: { personal: false, company: false, shared_synth: false },
    personal:
      index === 0
        ? { ...connected, account_label: "avery@example.org" }
        : index === 1
          ? {
              ...connected,
              state: "needs-reconnect",
              state_reason: "token-refused",
            }
          : null,
    company:
      index === 2
        ? { ...connected }
        : index === 3
          ? { ...connected, state: "needs-reconnect" }
          : null,
    enabled_by: index < 7 ? "host:operator" : null,
    enabled_at: index < 7 ? "2026-11-28T12:00:00Z" : null,
  }));
}

async function start(
  page: Page,
  options: {
    admin?: boolean;
    services?: ServiceView[];
    reason?: Connections["reason"];
    waitForSignIn?: Promise<void>;
  } = {},
) {
  mockLangGraphAPI(page, { threads: [] });
  const settings: Connections = {
    administrator: options.admin ?? false,
    reason: options.reason ?? null,
    sign_in: !options.reason,
    return_address: "https://workspace.example.org/api/connections/callback",
    returned: null,
    services: options.services ?? services(),
  };
  const calls: { path: string; method: string; body?: unknown }[] = [];
  await page.route("**/images/services/sample-mail.svg", (route) =>
    route.fulfill({
      contentType: "image/svg+xml",
      body: sampleLogo,
    }),
  );
  await page.route("**/api/mcp/**", (route) =>
    route.fulfill({ json: { mcp_servers: {} } }),
  );
  await page.route(/\/api\/connections(?:\/|\?|$)/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    if (path === "/api/connections" && method === "GET") {
      const returned = url.searchParams.get("returned")
        ? settings.returned
        : null;
      await route.fulfill({ json: { ...settings, returned } });
      if (returned) settings.returned = null;
      return;
    }
    calls.push({ path, method, body: request.postDataJSON() as unknown });
    if (path.endsWith("/sign-in")) {
      await options.waitForSignIn;
      await route.fulfill({ json: { authorize_url: serviceURL } });
    } else if (path.endsWith("/check")) {
      await route.fulfill({ json: { state: "connected", problem: null } });
    } else if (method === "DELETE") {
      const row = settings.services.find((row) =>
        path.endsWith(row.service_id),
      );
      if (row) row.personal = null;
      await route.fulfill({ json: { revoked: true } });
    } else if (path.includes("/services/")) {
      const row = settings.services.find((row) =>
        path.endsWith(row.service_id),
      );
      if (row)
        row.status = (request.postDataJSON() as { enabled: boolean }).enabled
          ? "on"
          : "off";
      await route.fulfill({ json: { ok: true } });
    } else {
      await route.fulfill({ status: 404, json: { reason: "not-found" } });
    }
  });
  return { settings, calls };
}

function group(page: Page, name: string) {
  return page.getByRole("region", { name, exact: true });
}

test("a member with no connected accounts sees one quiet empty state", async ({
  page,
}) => {
  await start(page, { services: [], reason: "no-secret" });
  await page.goto(settingsPath);
  await expect(
    page.getByText(/No services are switched on for your company yet/),
  ).toBeVisible();
  await expect(
    page.getByText(/Connecting services is not available right now/),
  ).toHaveCount(0);
  await expect(page.getByText(/Your connections are kept/)).toHaveCount(0);
});

test("personal rows sort by name and company rows are read only @phone", async ({
  page,
}) => {
  const { settings } = await start(page);
  await page.goto(settingsPath);
  await expect(
    page.getByRole("heading", { name: "Your connections", exact: true }),
  ).toBeVisible();
  await expect(group(page, "Your connections").getByRole("button")).toHaveText([
    /Sample Calendar.*Needs reconnecting/,
    /Sample Mail.*Connected as/,
  ]);
  const company = group(page, "Company connections");
  await expect(company.getByRole("button")).toHaveCount(0);
  await expect(
    company.getByText("Needs reconnecting. Ask an administrator.", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Documents and notes" }),
  ).toHaveCount(0);
  const samples = settings.services.filter((row) => row.status === "on");
  settings.services = [
    ...samples,
    ...samples.slice(0, 6).map((row) => ({
      ...row,
      name: row.name + " 2",
      service_id: row.service_id + "-2",
      personal: null,
    })),
  ];
  await page.reload();
  await expect(
    group(page, "Add a connection").getByRole("heading", {
      name: "Documents and notes",
    }),
  ).toBeVisible();
});

test("sign-in opens from the service sheet and returns to the focused connected row @phone", async ({
  page,
}) => {
  let allowSignIn!: () => void;
  const waitForSignIn = new Promise<void>((resolve) => {
    allowSignIn = resolve;
  });
  const { settings, calls } = await start(page, { waitForSignIn });
  let outcome: "connected" | "refused" = "refused";
  await page.route(serviceURL, (route) =>
    route.fulfill({
      contentType: "text/html",
      body: '<title>Sample sign-in</title><a href="/finish">Allow access</a>',
    }),
  );
  await page.route("https://accounts.example.com/finish", async (route) => {
    if (outcome === "connected") {
      settings.services.find(
        (row) => row.service_id === "sample-notes",
      )!.personal = { ...connected };
    }
    settings.returned = {
      service_id: "sample-notes",
      scope: "personal",
      outcome,
      detail: null,
    };
    const callback = new URL(settingsPath + "&connection_return=1", returnURL)
      .href;
    await route.fulfill({
      contentType: "text/html",
      body: `<script>location.replace(${JSON.stringify(callback)})</script>`,
    });
  });
  await page.goto(settingsPath);
  const returnURL = page.url();
  const row = group(page, "Add a connection").getByRole("button", {
    name: "Sample Notes",
  });
  await row.click();
  const sheet = page.getByRole("dialog", { name: "Sample Notes", exact: true });
  await expect(sheet.getByText("Not connected", { exact: true })).toBeVisible();
  await expect(
    sheet.getByText(/You will go to Sample Notes to sign in/),
  ).toBeVisible();
  await sheet.getByRole("button", { name: "Connect", exact: true }).click();
  const opening = sheet.getByRole("button", { name: "Opening Sample Notes…" });
  await expect(opening).toBeVisible();
  await expect(opening).toBeDisabled();
  allowSignIn();
  await expect(page).toHaveURL(serviceURL);
  expect(calls.at(-1)).toEqual({
    path: "/api/connections/sample-notes/sign-in",
    method: "POST",
    body: { scope: "personal", return_to: settingsPath },
  });
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "Add a connection" }),
  ).toBeVisible();
  await row.click();
  await sheet.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(page).toHaveURL(serviceURL);
  await page.getByRole("link", { name: "Allow access" }).click();
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Sample Notes was not connected." }),
  ).toBeVisible();
  outcome = "connected";
  await row.click();
  const retry = sheet.getByRole("button", { name: "Connect", exact: true });
  await expect(retry).toBeEnabled();
  await retry.click();
  await expect(page).toHaveURL(serviceURL);
  await page.getByRole("link", { name: "Allow access" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Sample Notes is connected." }),
  ).toBeVisible();
  await expect(
    group(page, "Your connections").getByRole("button", {
      name: "Sample Notes",
    }),
  ).toBeFocused();
});

test("company sign-in leaves both Settings panels before opening the service @phone", async ({
  page,
}) => {
  const { calls } = await start(page, { admin: true });
  await page.route(serviceURL, (route) =>
    route.fulfill({
      contentType: "text/html",
      body: "<title>Sample sign-in</title>",
    }),
  );
  await page.goto(settingsPath);
  await page
    .getByRole("button", { name: "Company connections", exact: true })
    .click();
  const company = page.getByRole("dialog", {
    name: "Company connections",
    exact: true,
  });
  await company
    .getByRole("listitem")
    .filter({ has: page.getByText("Sample Board", { exact: true }) })
    .getByRole("button", { name: "Connect for the company", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Continue to Sample Board", exact: true })
    .click();
  await expect(page).toHaveURL(serviceURL);
  expect(calls.at(-1)).toEqual({
    path: "/api/connections/sample-board/sign-in",
    method: "POST",
    body: { scope: "company", return_to: settingsPath },
  });
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "For the company" }),
  ).toBeVisible();
  await expect(company).toHaveCount(0);
});

test("check feedback and disconnect move the service back to the available list @phone", async ({
  page,
}) => {
  const { calls } = await start(page);
  await page.goto(settingsPath);
  await group(page, "Your connections")
    .getByRole("button", { name: "Sample Mail" })
    .click();
  const sheet = page.getByRole("dialog", { name: "Sample Mail", exact: true });
  await expect(sheet.getByText(/To let a synth use it/)).toBeVisible();
  await sheet.getByRole("button", { name: "Check", exact: true }).click();
  await expect(sheet.getByRole("status")).toHaveText("It works.");
  expect(calls.at(-1)?.path).toBe("/api/connections/sample-mail/check");
  await sheet.getByRole("button", { name: "Disconnect", exact: true }).click();
  const confirm = page.getByRole("dialog", { name: "Disconnect Sample Mail?" });
  await expect(confirm).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(confirm.locator(":focus")).toHaveCount(1);
  await page.goBack();
  await expect(confirm).toHaveCount(0);
  await expect(sheet).toBeVisible();
  await sheet.getByRole("button", { name: "Disconnect", exact: true }).click();
  await confirm
    .getByRole("button", { name: "Disconnect", exact: true })
    .click();
  await expect(sheet).toHaveCount(0);
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Sample Mail is disconnected." }),
  ).toBeVisible();
  await expect(
    group(page, "Add a connection").getByRole("button", {
      name: "Sample Mail",
    }),
  ).toBeFocused();
});

test("a moved account has a warning and separate reconnect and disconnect actions @phone", async ({
  page,
}) => {
  await start(page);
  await page.goto(settingsPath);
  await group(page, "Your connections")
    .getByRole("button", { name: "Sample Calendar" })
    .click();
  const sheet = page.getByRole("dialog", {
    name: "Sample Calendar",
    exact: true,
  });
  await expect(
    sheet.getByText(/Sample Calendar stopped accepting this connection/),
  ).toBeVisible();
  await expect(
    sheet.getByRole("button", { name: "Reconnect", exact: true }),
  ).toBeVisible();
  await expect(
    sheet.getByRole("button", { name: "Disconnect", exact: true }),
  ).toBeVisible();
});

test("an administrator opens three panels and switches a service after confirmation @phone", async ({
  page,
}) => {
  const { calls } = await start(page, { admin: true });
  await page.goto(settingsPath);
  await expect(
    page.getByRole("heading", { name: "For the company" }),
  ).toBeVisible();
  const opener = page.getByRole("button", { name: "Services", exact: true });
  await expect(opener).toContainText("7 of 8 switched on");
  await opener.click();
  const panel = page.getByRole("dialog", { name: "Services", exact: true });
  const toggle = panel.getByRole("switch", {
    name: "Switch Sample Board on for the company",
  });
  await toggle.click();
  const confirm = page.getByRole("dialog", {
    name: "Switch Sample Board off?",
  });
  await confirm.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(toggle).toBeFocused();
  await toggle.click();
  await confirm
    .getByRole("button", { name: "Switch off", exact: true })
    .click();
  await expect(toggle).not.toBeChecked();
  await expect(toggle).toBeFocused();
  expect(calls.at(-1)).toEqual({
    path: "/api/connections/services/sample-board",
    method: "PUT",
    body: { enabled: false },
  });
  await toggle.click();
  await expect(toggle).toBeChecked();
  await page.goBack();
  await expect(panel).toHaveCount(0);
  await page
    .getByRole("button", { name: "Company connections", exact: true })
    .click();
  const company = page.getByRole("dialog", {
    name: "Company connections",
    exact: true,
  });
  await expect(
    company.getByText("Not connected", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    company
      .getByRole("button", { name: "Connect for the company", exact: true })
      .first(),
  ).toBeVisible();
  await page.goBack();
  await expect(company).toHaveCount(0);
  await page
    .getByRole("button", { name: "Add by address", exact: true })
    .click();
  await expect(
    page.getByRole("dialog", { name: "Add by address", exact: true }),
  ).toContainText("Add by address");
});

for (const width of [320, 360, 375, 768, 1280]) {
  test(`service sheets and tiles fit at ${width}px in both themes @phone`, async ({
    page,
    isMobile,
  }) => {
    test.skip(width < 768 !== isMobile, "Use the matching pointer context");
    await page.setViewportSize({ width, height: width < 768 ? 640 : 800 });
    const snapshot = services();
    const first = snapshot[0]!;
    first.name = "Sample Mail " + "A".repeat(28);
    first.personal = {
      ...connected,
      account_label: "a".repeat(60) + "@example.org",
    };
    await start(page, { services: snapshot });
    for (const theme of ["light", "dark"]) {
      await page.addInitScript(
        (theme) => localStorage.setItem("theme", theme),
        theme,
      );
      await page.goto(settingsPath);
      const row = group(page, "Your connections").getByRole("button", {
        name: first.name,
        exact: true,
      });
      await expect(row).toBeVisible();
      const tile = row.locator("[aria-hidden=true]").first();
      await expect(tile).toHaveCSS("background-color", "rgb(255, 255, 255)");
      await expect(tile.locator("img")).toHaveAttribute("alt", "");
      expect(
        await tile.evaluate((element) => element.getBoundingClientRect().width),
      ).toBe(36);
      expect(
        await tile
          .locator("img")
          .evaluate((element) => element.getBoundingClientRect().width),
      ).toBe(20);
      await row.click();
      const sheet = page.getByRole("dialog", { name: first.name, exact: true });
      await expect(sheet).toBeVisible();
      const sizing = await sheet.evaluate((element) => ({
        height: element.getBoundingClientRect().height,
        scrollWidth: element.scrollWidth,
        clientWidth: element.clientWidth,
        buttons: Array.from(element.querySelectorAll("button")).map(
          (button) => button.offsetHeight,
        ),
      }));
      expect(sizing.height).toBeLessThanOrEqual(
        (page.viewportSize()?.height ?? 640) - 24,
      );
      expect(sizing.scrollWidth).toBeLessThanOrEqual(sizing.clientWidth);
      expect(
        sizing.buttons.every((height) => height >= (isMobile ? 44 : 36)),
      ).toBe(true);
      const large = sheet.locator("img");
      expect(
        await large.evaluate(
          (element) => element.getBoundingClientRect().width,
        ),
      ).toBe(32);
      expect(
        await large.evaluate(
          (element) => element.parentElement!.getBoundingClientRect().width,
        ),
      ).toBe(48);
      await page.goBack();
      await expect(row).toBeFocused();
    }
  });
}
