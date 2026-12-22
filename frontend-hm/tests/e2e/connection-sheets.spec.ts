import { expect, test, type Page } from "@playwright/test";

import type {
  Connection,
  Connections,
  ServiceView,
} from "../../src/core/connections/types";
import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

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
    picture: name === "Mail" ? exampleService("sample-mail").picture : null,
    description: {
      en: `Read and organize records in Sample ${name}.`,
      zh: "读取和整理记录。",
    },
    category: exampleService("sample-" + name.toLowerCase()).category,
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
    ...(options.admin ? { catalogue: "ready" as const } : {}),
    categories: sampleCategories,
    reason: options.reason ?? null,
    sign_in: !options.reason,
    return_address: "https://workspace.example.org/api/connections/callback",
    returned: null,
    services: (options.services ?? services()).map((row) => ({
      // Only an administrator's answer counts the connections.
      ...(options.admin && {
        connection_count: Number(!!row.personal) + Number(!!row.company),
      }),
      ...row,
    })),
  };
  const calls: { path: string; method: string; body?: unknown }[] = [];
  await page.route("**/api/mcp/**", (route) =>
    route.fulfill({ json: { mcp_servers: {} } }),
  );
  await page.route(/\/api\/connections(?:\/|\?|$)/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    if (path === exampleService("sample-mail").picture && method === "GET") {
      await route.fulfill({ contentType: "image/svg+xml", body: sampleLogo });
      return;
    }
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
    /Sample Mail.*avery@example\.org/,
  ]);
  const company = group(page, "Company connections");
  await expect(company.getByRole("button")).toHaveCount(0);
  await expect(
    company.getByText("Needs reconnecting. Ask an administrator.", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Writing and planning" }),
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
      name: "Writing and planning",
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
    .getByRole("button", {
      name: "Connect for the company: Sample Board",
      exact: true,
    })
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

test("where a vendor keeps what a person always allows, the own window, its disconnect and the company question say so @phone", async ({
  page,
}) => {
  const rows = services().map((row) => ({
    ...row,
    shared: { vendor: "Sample Suite", services: [row.name] },
    approvals_address:
      row.service_id === "sample-mail" || row.service_id === "sample-board"
        ? "console.example.com/approvals"
        : null,
  }));
  await start(page, { admin: true, services: rows });
  await page.goto(settingsPath);
  await group(page, "Your connections")
    .getByRole("button", { name: "Sample Mail" })
    .click();
  const sheet = page.getByRole("dialog", { name: "Sample Mail", exact: true });
  await sheet.getByRole("button", { name: "Check", exact: true }).click();
  await expect(sheet.getByRole("status")).toHaveText("It works.");
  const link = sheet.getByRole("link", {
    name: "console.example.com/approvals",
  });
  await expect(link).toHaveAttribute(
    "href",
    "https://console.example.com/approvals",
  );
  await expect(link.locator("xpath=..")).toHaveText(
    "What you chose to always allow at Sample Suite is kept there for 90 days. To see it or take it back, open console.example.com/approvals and choose Permissions.",
  );
  await sheet.getByRole("button", { name: "Disconnect", exact: true }).click();
  await expect(
    page
      .getByRole("dialog", { name: "Disconnect Sample Mail?" })
      .getByText(
        "What you chose to always allow stays at Sample Suite until you remove it at console.example.com/approvals, or for 90 days.",
      ),
  ).toBeVisible();
  await page.goBack();
  await page.goBack();
  await page
    .getByRole("button", { name: "Company connections", exact: true })
    .click();
  for (const [service, asks] of [
    ["Sample Board", true],
    ["Sample Desk", false],
  ] as const) {
    await page
      .getByRole("dialog", { name: "Company connections", exact: true })
      .getByRole("listitem")
      .filter({ has: page.getByText(service, { exact: true }) })
      .getByRole("button", {
        name: `Connect for the company: ${service}`,
        exact: true,
      })
      .click();
    const question = page.getByRole("dialog", {
      name: `Connect ${service} for the company?`,
    });
    await expect(
      question.getByText(/Sample Suite may ask whoever asked/),
    ).toHaveCount(asks ? 1 : 0);
    await expect(question.getByText(/Nothing asks anyone/)).toHaveCount(
      asks ? 0 : 1,
    );
    await page.goBack();
  }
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

for (const connection of [
  { name: "Sample Calendar", action: "Reconnect", administrator: true },
  { name: "Sample Board", action: "Done", administrator: false },
  { name: "Sample Board", action: "Done", administrator: true },
  { name: "Sample Mail", action: "Check", administrator: true },
  { name: "Sample Desk", action: "Connect", administrator: true },
]) {
  test(`opening ${connection.name} focuses ${connection.action} for a ${connection.administrator ? "administrator" : "member"} @phone`, async ({
    page,
    isMobile,
  }) => {
    const rows = services();
    const removed = rows.find((row) => row.name === "Sample Board")!;
    removed.status = "no-longer-offered";
    removed.personal = { ...connected, state: "no-longer-offered" };
    await start(page, { admin: connection.administrator, services: rows });
    if (!connection.administrator) {
      await page.route("**/api/v1/auth/me", (browserRoute) =>
        browserRoute.fulfill({
          json: {
            id: "default",
            email: "reader@example.test",
            system_role: "user",
            needs_setup: false,
          },
        }),
      );
    }
    if (!isMobile) await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(settingsPath);
    const row = page.getByRole("button", {
      name: connection.name,
      exact: true,
    });
    await row.evaluate((button: HTMLElement) =>
      button.focus({ preventScroll: true }),
    );
    await expect(row).toBeFocused();
    await page.keyboard.press("Enter");
    const sheet = page.getByRole("dialog", {
      name: connection.name,
      exact: true,
    });
    const action = sheet.getByRole("button", {
      name: connection.action,
      exact: true,
    });
    await expect(action).toBeFocused();
    await expect(action).toHaveCSS("outline-width", "2px");
    if (connection.action === "Done" || connection.action === "Reconnect") {
      await expect(
        sheet.getByRole("button", { name: "Disconnect", exact: true }),
      ).toBeVisible();
    }
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(row).toBeFocused();
  });
}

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
    company.getByRole("button", { name: /^Connect for the company: / }).first(),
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

test("a catalogue setup guide keeps its link and return address in the supplied steps @phone @webkit", async ({
  page,
}) => {
  const mail = exampleService("sample-mail");
  const calendar = exampleService("sample-calendar");
  await start(page, { admin: true, services: [mail, calendar] });
  await page.goto(settingsPath);
  await page.getByRole("button", { name: "Services", exact: true }).click();
  const servicesPanel = page.getByRole("dialog", { name: "Services" });
  await servicesPanel
    .getByRole("listitem")
    .filter({ has: page.getByText(mail.name, { exact: true }) })
    .getByRole("button", { name: "Set up" })
    .click();
  const guide = page.getByRole("dialog", {
    name: "Set up Sample Calendar and Sample Mail",
  });
  const step = guide.locator("ol > li");
  await expect(step).toHaveCount(3);
  await expect(step.nth(0).locator("strong")).toHaveText(["Apps", "New app"]);
  const link = step.nth(0).getByRole("link", {
    name: "console.example.com/apps (opens in a new tab)",
  });
  await expect(link).toHaveText("console.example.com/apps");
  await expect(link).toHaveAttribute(
    "href",
    "https://console.example.com/apps",
  );
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(
    step.nth(1).getByRole("textbox", { name: "Return address" }),
  ).toHaveValue("https://workspace.example.org/api/connections/callback");
  await expect(step.nth(1).getByRole("button", { name: "Copy" })).toBeVisible();
  await expect(guide.getByRole("button", { name: "Copy" })).toHaveCount(1);
  await expect(
    guide.getByText(
      "Only accounts of your company at Sample Suite can connect Sample Calendar and Sample Mail.",
    ),
  ).toBeVisible();
});

for (const guideLength of [0, 3, 7]) {
  test(`a ${guideLength}-step company setup keeps its actions in view @phone`, async ({
    page,
    isMobile,
  }) => {
    const viewports = isMobile
      ? [
          { width: 360, height: 640 },
          { width: 320, height: 568 },
          { width: 375, height: 667 },
          { width: 360, height: 480 },
        ]
      : [
          { width: 1280, height: 800 },
          { width: 768, height: 1024 },
        ];
    const mail = exampleService("sample-mail");
    const calendar = exampleService("sample-calendar");
    const setup = mail.setup!;
    const guide = setup.guide!;
    if (guideLength === 0) {
      setup.guide = null;
    } else if (guideLength === 7) {
      guide.steps.push(
        ...Array.from({ length: 4 }, (_, index) => ({
          text: {
            en: `Confirm the description for option ${index + 1}.`,
            zh: `确认选项 ${index + 1} 的说明。`,
          },
          return_address: false,
          link: null,
        })),
      );
    }
    await start(page, { admin: true, services: [mail, calendar] });
    for (const viewport of viewports) {
      await test.step(`${viewport.width} × ${viewport.height}`, async () => {
        await page.setViewportSize(viewport);
        await page.goto(settingsPath);
        await page
          .getByRole("button", { name: "Services", exact: true })
          .click();
        await page
          .getByRole("dialog", { name: "Services" })
          .getByRole("listitem")
          .filter({ has: page.getByText(mail.name, { exact: true }) })
          .getByRole("button", { name: "Set up" })
          .click();
        const dialog = page.getByRole("dialog", {
          name: "Set up Sample Calendar and Sample Mail",
        });
        const title = dialog.getByRole("heading");
        const cancel = dialog.getByRole("button", { name: "Cancel" });
        const save = dialog.getByRole("button", { name: "Save" });
        await expect(dialog.locator("ol > li")).toHaveCount(guideLength);
        await expect(title).toBeInViewport({ ratio: 1 });
        await expect(cancel).toBeInViewport({ ratio: 1 });
        await expect(save).toBeInViewport({ ratio: 1 });

        const body = dialog.getByRole("form");
        const clientSecret = dialog.getByLabel("Client secret");
        // A phone opens at the top, the focus on the title.
        if (viewport.width < 768) {
          await expect(title).toBeFocused();
          expect(await body.evaluate((element) => element.scrollTop)).toBe(0);
        }
        if (guideLength === 7) {
          const link = dialog.getByRole("link");
          const returnAddress = dialog.getByRole("textbox", {
            name: "Return address",
          });
          if (viewport.width < 768) {
            await page.keyboard.press("Tab");
          } else {
            await expect(returnAddress).toBeFocused();
            expect(
              await returnAddress.evaluate((element: HTMLInputElement) =>
                element.value.slice(
                  element.selectionStart!,
                  element.selectionEnd!,
                ),
              ),
            ).toBe(await returnAddress.inputValue());
            await page.keyboard.press("Shift+Tab");
          }
          await expect(link).toBeFocused();
          for (const target of [
            returnAddress,
            dialog.getByRole("button", { name: "Copy" }),
            dialog.getByLabel("Client ID"),
            clientSecret,
            cancel,
            save,
          ]) {
            await page.keyboard.press("Tab");
            await expect(target).toBeFocused();
            await expect(target).toBeInViewport({ ratio: 1 });
          }
          await expect
            .poll(() => body.evaluate((element) => element.scrollTop))
            .toBeGreaterThan(0);
        } else {
          await clientSecret.scrollIntoViewIfNeeded();
        }
        await expect(clientSecret).toBeInViewport({ ratio: 1 });
        expect(
          await body.evaluate(
            (element) => element.scrollWidth - element.clientWidth,
          ),
        ).toBe(0);
        await expect(title).toBeInViewport({ ratio: 1 });
        await expect(cancel).toBeInViewport({ ratio: 1 });
        await expect(save).toBeInViewport({ ratio: 1 });

        const overflow = await dialog.evaluate((element) => ({
          horizontal: element.scrollWidth - element.clientWidth,
          vertical: element.scrollHeight - element.clientHeight,
          bodyHorizontal:
            document.documentElement.scrollWidth - window.innerWidth,
        }));
        expect(overflow).toEqual({
          horizontal: 0,
          vertical: 0,
          bodyHorizontal: 0,
        });
      });
    }
  });
}

test("a long text-only confirmation can be scrolled by keyboard @phone", async ({
  page,
}) => {
  const calendar = exampleService("sample-calendar");
  calendar.company = { ...connected, can_cancel_at_service: false };
  calendar.disconnect_note = {
    personal: null,
    company: {
      en: Array(24)
        .fill(
          "The company can renew this connection from its Sample Calendar account.",
        )
        .join(" "),
      zh: "公司可以在其示例日历账户中续订此连接。".repeat(24),
    },
  };
  await start(page, { admin: true, services: [calendar] });
  await page.setViewportSize({ width: 360, height: 480 });
  await page.goto(settingsPath);
  await page
    .getByRole("button", { name: "Company connections", exact: true })
    .click();
  await page
    .getByRole("dialog", { name: "Company connections", exact: true })
    .getByRole("button", { name: "Details: Sample Calendar", exact: true })
    .click();
  await page
    .getByRole("dialog", { name: "Sample Calendar", exact: true })
    .getByRole("button", { name: "Disconnect", exact: true })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Disconnect Sample Calendar?",
    exact: true,
  });
  const region = dialog.getByRole("form", {
    name: "Disconnect Sample Calendar?",
  });
  await expect(region).toHaveAttribute("tabindex", "0");
  const cancel = dialog.getByRole("button", { name: "Cancel", exact: true });
  await cancel.focus();
  await page.keyboard.press("Shift+Tab");
  await expect(region).toBeFocused();
  await page.keyboard.press("PageDown");
  await expect
    .poll(() => region.evaluate((node) => node.scrollTop))
    .toBeGreaterThan(0);
  await expect(cancel).toBeInViewport({ ratio: 1 });
});

for (const administrator of [false, true]) {
  test(`a removed service offers only disconnection for the ${administrator ? "administrator" : "member"} @phone`, async ({
    page,
  }) => {
    const mail = exampleService("sample-mail");
    await start(page, {
      admin: administrator,
      services: [
        {
          ...mail,
          picture: null,
          glyph: null,
          status: "no-longer-offered",
          personal: { ...connected, state: "no-longer-offered" },
        },
      ],
    });
    await page.goto(settingsPath);
    const entry = page.getByRole("button", { name: mail.name, exact: true });
    await expect(entry.getByText("Not available")).toBeVisible();
    await entry.click();
    const panel = page.getByRole("dialog", { name: mail.name });
    await expect(
      panel.getByText(
        administrator
          ? /is not in this installation.s list of services.*connection. It is kept/
          : /is not available here right now.*connection. It is kept. Ask an administrator\./,
      ),
    ).toBeVisible();
    await expect(
      panel.getByRole("button", { name: "Disconnect" }),
    ).toBeVisible();
    await expect(
      panel.getByRole("button", { name: /Reconnect|Check/ }),
    ).toHaveCount(0);
    if (!administrator)
      await expect(panel.getByText(/list of services|provider/)).toHaveCount(0);
  });
}

for (const theme of ["light", "dark"] as const) {
  test(`the shared service tiles keep their dimensions and fallbacks in ${theme} @phone`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: theme });
    const mail = exampleService("sample-mail");
    const pay = exampleService("sample-pay");
    const board = exampleService("sample-board");
    const notes = exampleService("sample-notes");
    const calendar = exampleService("sample-calendar");
    await start(page, {
      services: [
        mail,
        { ...pay, offered: { ...pay.offered, personal: "sign-in" } },
        board,
        { ...notes, name: "§ Sample Notes", picture: null, glyph: null },
        {
          ...calendar,
          picture: "/api/connections/services/unreadable/picture",
        },
      ],
    });
    await page.route(
      "**/api/connections/services/unreadable/picture",
      (request) => request.fulfill({ status: 404 }),
    );
    await page.goto(settingsPath);
    const tile = (name: string) =>
      page
        .getByRole("button", { name, exact: true })
        .locator("span[aria-hidden=true]")
        .first();
    const image = tile(mail.name).locator("img");
    await expect(image).toHaveCSS("object-fit", "contain");
    await expect(image).toHaveCSS("width", "20px");
    await expect(image).toHaveCSS("height", "20px");
    await expect(tile(mail.name)).toHaveCSS("width", "36px");
    await expect(tile(mail.name)).toHaveCSS("height", "36px");
    await expect(tile(mail.name)).toHaveCSS(
      "background-color",
      "rgb(255, 255, 255)",
    );
    await expect(tile(pay.name).locator(".lucide-credit-card")).toBeVisible();
    await expect(tile(board.name)).toHaveText("S");
    await expect(tile("§ Sample Notes").locator(".lucide-plug")).toBeVisible();
    await expect(
      tile(calendar.name).locator(".lucide-calendar-days"),
    ).toBeVisible();
    await expect(tile(calendar.name).locator("img")).toHaveCount(0);
    await page.getByRole("button", { name: mail.name, exact: true }).click();
    const detail = page.getByRole("dialog", { name: mail.name });
    const detailImage = detail.locator("img[alt='']");
    await expect(detailImage).toHaveCSS("width", "32px");
    await expect(detailImage.locator("..")).toHaveCSS("width", "48px");
  });
}
