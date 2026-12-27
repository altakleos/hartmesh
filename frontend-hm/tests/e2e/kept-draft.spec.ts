import { expect, test, type BrowserContext, type Page } from "@playwright/test";

import {
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

import { savedOffer } from "./utils/connection-offer";
import { mockLangGraphAPI } from "./utils/mock-api";
import {
  openSettingsFromMenu,
  openSettingsSection,
} from "./utils/settings-menu";

const threadId = "00000000-0000-0000-0000-000000000210";
const path = "/workspace/chats/" + threadId;
const GONE = "Your attached files are no longer here.";
const VENDOR = "https://signin.example.test/authorize";

const personal = {
  path: "Estimate.pdf",
  name: "Estimate.pdf",
  size: 3584,
  modified: 1730000000,
  virtual_path: "/mnt/user-data/files/Estimate.pdf",
  url: "/api/files/Estimate.pdf",
};

/** A chat in which the assistant offered to connect a service. */
const OFFER = [
  { type: "human", id: "question", content: "Who has not paid?" },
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
  { type: "ai", id: "answer", content: "Connect it and ask again." },
];

async function arrange(page: Page) {
  mockLangGraphAPI(page, {
    threads: [{ thread_id: threadId, title: "Invoices", messages: OFFER }],
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: 0 },
        },
        storage_spaces: {
          enabled: false,
          state: "off",
          reason: null,
          own: "ready",
          user_spaces: false,
        },
        file_browser: {
          versions: [1],
          storage_mode: "ordinary",
          operations: { personal: ["select"], shared: [], agent: [] },
        },
      },
    }),
  );
  await page.route("**/api/files", (route) =>
    route.fulfill({
      json: { files: [personal], count: 1, truncated: false },
    }),
  );
  await page.route("**/api/threads/*/uploads/from-conversation", (route) =>
    route.fulfill({
      json: {
        filename: "Estimate.pdf",
        virtual_path: "/mnt/user-data/uploads/Estimate.pdf",
        sha256: "b".repeat(64),
        size: 3584,
      },
    }),
  );
  await page.route("**/api/connections", (route) =>
    route.fulfill({
      json: {
        administrator: false,
        reason: null,
        sign_in: true,
        return_address: null,
        returned: null,
        services: [exampleService("sample-mail")],
        catalogue: "ready",
        categories: sampleCategories,
      },
    }),
  );
  await page.route("**/api/connections/sample-mail/sign-in", (route) =>
    route.fulfill({ json: { authorize_url: VENDOR } }),
  );
  // The service's page stays until the test leaves it.
  await page.route(VENDOR, (route) =>
    route.fulfill({ contentType: "text/html", body: "<h1>Sign in there</h1>" }),
  );
}

const box = (page: Page) => page.locator("textarea[name='message']");
const attached = (page: Page, name: string) =>
  page.getByTitle(name, { exact: true });

// With the key: a file makes the message box taller, the conversation moves up,
// and a pointer that is down during that move comes up beside the button.
const connect = (page: Page) =>
  savedOffer(page, "Sample Mail")
    .getByRole("button", { name: "Connect", exact: true })
    .press("Enter");
const away = (page: Page) =>
  expect(page.getByText("Sign in there")).toBeVisible();

async function fill(page: Page) {
  await page.goto(path);
  await expect(savedOffer(page, "Sample Mail")).toBeVisible();
  await box(page).fill("Here is the list, please go through it.");
  await page
    .locator("input[type='file']")
    .first()
    .setInputFiles([
      {
        name: "open-invoices.csv",
        mimeType: "text/csv",
        buffer: Buffer.from("number,amount\n17,40\n"),
      },
      {
        name: "notes.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("Ask first."),
      },
    ]);
  await expect(attached(page, "open-invoices.csv")).toBeVisible();
}

async function leave(page: Page) {
  await fill(page);
  await connect(page);
  await away(page);
}

/** What the database holds, read on a page that has no message box. */
async function records(page: Page) {
  return page.evaluate(
    () =>
      new Promise<number>((resolve, reject) => {
        const open = indexedDB.open("deerflow:kept-draft");
        open.onupgradeneeded = () =>
          open.result.createObjectStore("drafts", { keyPath: "id" });
        open.onerror = () => reject(new Error("not opened"));
        open.onsuccess = () => {
          const all = open.result
            .transaction("drafts")
            .objectStore("drafts")
            .count();
          all.onsuccess = () => {
            open.result.close();
            resolve(all.result);
          };
        };
      }),
  );
}

async function expectAllThere(page: Page) {
  await expect(attached(page, "open-invoices.csv")).toBeVisible();
  await expect(attached(page, "notes.txt")).toBeVisible();
  await expect(box(page)).toHaveValue(
    "Here is the list, please go through it.",
  );
}

async function expectNoFiles(page: Page) {
  await expect(savedOffer(page, "Sample Mail")).toBeVisible();
  // Long enough for the database to have answered.
  await page.waitForTimeout(500);
  await expect(attached(page, "open-invoices.csv")).toHaveCount(0);
}

test("typed text and attached files are there after the sign-in, once @phone", async ({
  page,
}) => {
  await arrange(page);
  await leave(page);
  await page.goto(path + "?connection_return=1");
  await expectAllThere(page);
  await page.reload();
  await expectNoFiles(page);
});

for (const [ending, returned, told, account] of [
  [
    "cancelled",
    { outcome: "declined" },
    "Sample Mail was not connected. You did not allow",
    null,
  ],
  [
    "refused",
    { outcome: "private-account" },
    "Sample Mail was not connected. This is a private",
    null,
  ],
  [
    "made with another account",
    { outcome: "connected" },
    "Sample Mail is connected as other@example.test.",
    "other@example.test",
  ],
] as const)
  test(`they are there after a sign-in that was ${ending} @phone`, async ({
    page,
  }) => {
    await arrange(page);
    const mail = exampleService("sample-mail");
    await page.route(/\/api\/connections\?returned=1$/, (route) =>
      route.fulfill({
        json: {
          administrator: false,
          reason: null,
          sign_in: true,
          return_address: null,
          returned: {
            service_id: "sample-mail",
            scope: "personal",
            detail: null,
            ...returned,
          },
          services: [
            account
              ? {
                  ...mail,
                  personal: {
                    state: "connected",
                    reason: null,
                    account_label: account,
                    connected_by: null,
                    connected_at: null,
                    method: "sign-in",
                    can_cancel_at_service: false,
                    agent_count: 0,
                  },
                }
              : mail,
          ],
          catalogue: "ready",
          categories: sampleCategories,
        },
      }),
    );
    await leave(page);
    await page.goto(path + "?connection_return=1");
    await expect(page.getByText(told)).toBeVisible();
    await expectAllThere(page);
  });

test("they are there after going back instead of signing in @phone", async ({
  page,
}) => {
  await arrange(page);
  await leave(page);
  await page.goBack();
  await expectAllThere(page);
});

test("they are there when the tab was closed on the way @phone", async ({
  page,
  context,
}: {
  page: Page;
  context: BrowserContext;
}) => {
  await arrange(page);
  await leave(page);
  await page.close();
  const next = await context.newPage();
  await arrange(next);
  await next.goto(path);
  await expectAllThere(next);
});

test("they are dropped when the sign-in can no longer come back, and that is said once @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.clock.install();
  await leave(page);
  await page.clock.fastForward("16:00");
  await page.goto(path);
  await expectNoFiles(page);
  const told = page.getByRole("alert").filter({ hasText: GONE });
  await expect(told).toContainText("Attach them again.");
  await expect(told).toBeInViewport({ ratio: 1 });
  await expect(box(page)).toHaveValue(
    "Here is the list, please go through it.",
  );
  await told.getByRole("button", { name: "Dismiss" }).click();
  await expect(told).toHaveCount(0);
  await page.reload();
  await expectNoFiles(page);
  await expect(told).toHaveCount(0);
});

test("the notice stays when a phone is turned, until it is dismissed", async ({
  page,
}) => {
  const [upright, across] = [
    { width: 360, height: 780 },
    { width: 780, height: 360 },
  ];
  await page.setViewportSize(upright);
  await arrange(page);
  await page.clock.install();
  await leave(page);
  await page.clock.fastForward("16:00");
  await page.goto(path);
  const told = page.getByRole("alert").filter({ hasText: GONE });
  await expect(told).toBeVisible();
  for (const size of [across, upright]) {
    await page.setViewportSize(size);
    // Long enough for the box to be built anew and to have asked again.
    await page.waitForTimeout(500);
    await expect(told).toBeVisible();
  }
  await told.getByRole("button", { name: "Dismiss" }).click();
  await expect(told).toHaveCount(0);
  await page.setViewportSize(across);
  await page.waitForTimeout(500);
  await expect(told).toHaveCount(0);
});

test("attaching a file again takes the notice away @phone", async ({
  page,
}) => {
  await arrange(page);
  await page.clock.install();
  await leave(page);
  await page.clock.fastForward("16:00");
  await page.goto(path);
  const told = page.getByRole("alert").filter({ hasText: GONE });
  await expect(told).toBeVisible();
  await page
    .locator("input[type='file'][multiple]")
    .first()
    .setInputFiles({
      name: "again.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("1"),
    });
  await expect(attached(page, "again.csv")).toBeVisible();
  await expect(told).toHaveCount(0);
});

test("text alone that ran out is not spoken of as a file", async ({ page }) => {
  await arrange(page);
  await page.clock.install();
  await page.goto(path);
  await box(page).fill("Only words.");
  await connect(page);
  await away(page);
  await page.clock.fastForward("16:00");
  await page.goto(path);
  await expect(box(page)).toHaveValue("Only words.");
  await page.waitForTimeout(500);
  await expect(page.getByText(GONE)).toHaveCount(0);
});

test("another account at the same browser gets none of it", async ({
  page,
}) => {
  await arrange(page);
  await leave(page);
  // The same conversation address, as somebody else.
  await page.route("**/nothing-here", (route) =>
    route.fulfill({ contentType: "text/html", body: "<p></p>" }),
  );
  await page.goto("/nothing-here");
  await page.evaluate(async () => {
    await new Promise<void>((resolve, reject) => {
      const open = indexedDB.open("deerflow:kept-draft");
      open.onsuccess = () => {
        const transaction = open.result.transaction("drafts", "readwrite");
        const store = transaction.objectStore("drafts");
        const all = store.getAll();
        all.onsuccess = () => {
          for (const record of all.result as { owner: string }[])
            store.put({ ...record, owner: "somebody-else" });
        };
        transaction.oncomplete = () => {
          open.result.close();
          resolve();
        };
      };
      open.onerror = () => reject(new Error("not opened"));
    });
    sessionStorage.clear();
  });
  await page.goto(path);
  await expectNoFiles(page);
});

test("signing out drops what was kept", async ({ page }) => {
  await arrange(page);
  await page.route("**/api/v1/auth/logout", (route) =>
    route.fulfill({ json: {} }),
  );
  await leave(page);
  await page.goto("/workspace/chats/new?settings=account");
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await page.waitForURL(/\/login/);
  await page.goto(path);
  await expectNoFiles(page);
});

test("until something is kept no page makes a database", async ({ page }) => {
  await arrange(page);
  for (const address of [path, "/login"]) {
    await page.goto(address);
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => indexedDB.databases())).toEqual([]);
  }
});

test("what has run out is gone at the next start of any page", async ({
  page,
}) => {
  await arrange(page);
  await page.clock.install();
  await leave(page);
  await page.clock.fastForward("16:00");
  // A page without a message box.
  await page.goto("/workspace/files");
  await expect.poll(() => records(page)).toBe(0);
  // The box still knows that something was kept.
  await page.goto(path);
  await expect(page.getByRole("alert").getByText(GONE)).toBeVisible();
});

test("a synth's conversation holds its file over the sign-in @phone", async ({
  page,
}) => {
  await arrange(page);
  await setupAgents(page, { messages: OFFER });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await box(page).fill("Here is the list.");
  await page
    .locator("input[type='file']")
    .first()
    .setInputFiles({
      name: "note.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Ask first."),
    });
  const chip = page.locator("form").getByText("note.txt").first();
  await expect(chip).toBeVisible();
  await connect(page);
  await away(page);
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}?connection_return=1`);
  await expect(chip).toBeVisible();
  await expect(box(page)).toHaveValue("Here is the list.");
});

test("what has not run out stays for a page that loads without a session", async ({
  page,
}) => {
  await arrange(page);
  await leave(page);
  await page.goto("/workspace/files");
  await page.waitForTimeout(500);
  expect(await records(page)).toBe(1);
});

test("losing the session drops what was kept", async ({ page }) => {
  await arrange(page);
  await page.clock.install();
  await leave(page);
  await page.goto("/workspace/chats/new");
  await expect(box(page)).toBeEditable();
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({ status: 401, json: {} }),
  );
  // With sign-in off the sign-in page leads straight back, so it is the
  // database that says what happened.
  await expect
    .poll(async () => {
      await page.clock.fastForward("02:00");
      await page.evaluate(() =>
        document.dispatchEvent(new Event("visibilitychange")),
      );
      return records(page).catch(() => -1);
    })
    .toBe(0);
});

test("each of two tabs that sign in at once gets its own back", async ({
  page,
  context,
}) => {
  await arrange(page);
  await fill(page);
  const second = await context.newPage();
  await arrange(second);
  await second.goto(path);
  await second
    .locator("input[type='file']")
    .first()
    .setInputFiles({
      name: "other.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Second tab."),
    });
  await expect(attached(second, "other.txt")).toBeVisible();
  await connect(page);
  await away(page);
  await connect(second);
  await away(second);
  await page.goto(path + "?connection_return=1");
  await expectAllThere(page);
  await expect(attached(page, "other.txt")).toHaveCount(0);
  await second.goto(path + "?connection_return=1");
  await expect(attached(second, "other.txt")).toBeVisible();
  await expect(attached(second, "open-invoices.csv")).toHaveCount(0);
});

test("a second tab gets a copy and takes nothing away", async ({
  page,
  context,
}) => {
  await arrange(page);
  await leave(page);
  const second = await context.newPage();
  await arrange(second);
  await second.goto(path);
  await expectAllThere(second);
  await page.goto(path + "?connection_return=1");
  await expectAllThere(page);
});

const SENTENCE = "Your attached files can't be kept while you are away.";

/** A browser that is full, or forbids it. */
function full() {
  IDBObjectStore.prototype.put = () => {
    throw new DOMException("full", "QuotaExceededError");
  };
}

/** A database that never answers. */
function silent() {
  // eslint-disable-next-line @typescript-eslint/unbound-method
  const open = IDBFactory.prototype.open;
  IDBFactory.prototype.open = function (name: string, version?: number) {
    return name === "deerflow:kept-draft"
      ? ({} as IDBOpenDBRequest)
      : open.call(this, name, version);
  };
}

for (const [how, broken] of [
  ["a full or forbidding browser", full],
  ["a database that does not answer", silent],
] as const) {
  test(`${how} is said before leaving, and leaving is the person's choice @phone`, async ({
    page,
  }) => {
    await page.addInitScript(broken);
    await arrange(page);
    await fill(page);
    await connect(page);
    const question = page.getByRole("dialog", { name: SENTENCE });
    await expect(question).toBeVisible({ timeout: 10_000 });
    await expect(question).toContainText("Attach them again afterwards.");
    await question.getByRole("button", { name: "Cancel" }).click();
    await expect(question).toHaveCount(0);
    await page.waitForTimeout(500);
    await expect(attached(page, "open-invoices.csv")).toBeVisible();
    expect(new URL(page.url()).pathname).toBe(path);
    await connect(page);
    await page
      .getByRole("dialog", { name: SENTENCE })
      .getByRole("button", { name: "Continue" })
      .click({ timeout: 10_000 });
    await away(page);
  });
}

test("one file that can't be read is said, and the other is kept", async ({
  page,
}) => {
  await page.addInitScript(() => {
    // eslint-disable-next-line @typescript-eslint/unbound-method
    const read = File.prototype.arrayBuffer;
    File.prototype.arrayBuffer = function () {
      return this.name === "notes.txt"
        ? Promise.reject(new DOMException("gone", "NotReadableError"))
        : read.call(this);
    };
  });
  await arrange(page);
  await fill(page);
  await connect(page);
  await page
    .getByRole("dialog", { name: SENTENCE })
    .getByRole("button", { name: "Continue" })
    .click();
  await away(page);
  await page.goto(path + "?connection_return=1");
  await expect(attached(page, "open-invoices.csv")).toBeVisible();
  await expect(attached(page, "notes.txt")).toHaveCount(0);
});

test('a file picked from "Files" is still attached afterwards', async ({
  page,
}) => {
  await arrange(page);
  await page.goto(path);
  await expect(savedOffer(page, "Sample Mail")).toBeVisible();
  await page.getByTestId("add-attachments-button").click();
  await page.getByRole("button", { name: "From My files" }).click();
  await page.getByRole("button", { name: "Estimate.pdf" }).click();
  const chip = page.getByRole("button", { name: "Remove Estimate.pdf" });
  await expect(chip).toBeVisible();
  await connect(page);
  await away(page);
  await page.goto(path + "?connection_return=1");
  await expect(chip).toBeVisible();
});

test("asked from Settings, Escape goes back to the button that asked @phone", async ({
  page,
}) => {
  await page.addInitScript(full);
  await arrange(page);
  await fill(page);
  await openSettingsFromMenu(page);
  await openSettingsSection(page, "Connections");
  // A phone titles an open section with its own name.
  const settings = page.getByRole("dialog", {
    name: /^(Settings|Connections)$/,
  });
  await settings.getByRole("button", { name: "Sample Mail" }).press("Enter");
  const button = page
    .getByRole("dialog", { name: "Sample Mail" })
    .getByRole("button", { name: "Connect", exact: true });
  await button.press("Enter");
  const question = page.getByRole("dialog", { name: SENTENCE });
  await expect(question).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(question).toHaveCount(0);
  await expect(button).toBeFocused();
});

for (const [how, pass] of [
  ["stays open", (page: Page) => page.clock.fastForward("17:00")],
  [
    "was open while the computer slept",
    async (page: Page) => {
      await page.clock.setSystemTime(Date.now() + 60 * 60 * 1000);
      await page.evaluate(() =>
        document.dispatchEvent(new Event("visibilitychange")),
      );
    },
  ],
] as const) {
  test(`what runs out goes while a page ${how}`, async ({ page }) => {
    await arrange(page);
    await page.clock.install();
    await leave(page);
    await page.goto("/artifacts/view");
    await page.waitForTimeout(500);
    expect(await records(page)).toBe(1);
    await pass(page);
    await expect.poll(() => records(page)).toBe(0);
  });
}

test("an ordinary request that finds the session gone drops what was kept", async ({
  page,
}) => {
  await arrange(page);
  await leave(page);
  await page.route("**/api/files", (route) =>
    route.fulfill({ status: 401, json: {} }),
  );
  await page.goto("/workspace/files");
  await expect.poll(() => records(page).catch(() => -1)).toBe(0);
});
