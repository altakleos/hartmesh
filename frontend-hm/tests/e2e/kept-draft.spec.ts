import { expect, test, type BrowserContext, type Page } from "@playwright/test";

import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

import { savedOffer } from "./utils/connection-offer";
import { mockLangGraphAPI } from "./utils/mock-api";

const threadId = "00000000-0000-0000-0000-000000000210";
const path = "/workspace/chats/" + threadId;
const VENDOR = "https://signin.example.test/authorize";

async function arrange(page: Page, { synthStart = true } = {}) {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: threadId,
        title: "Invoices",
        messages: [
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
        ],
      },
    ],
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
        ...(synthStart ? { synth_start: true } : {}),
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

async function leave(page: Page) {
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
  await savedOffer(page, "Sample Mail")
    .getByRole("button", { name: "Connect", exact: true })
    .click();
  await expect(page.getByText("Sign in there")).toBeVisible();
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

test("they are dropped when the sign-in can no longer come back", async ({
  page,
}) => {
  await arrange(page);
  await page.clock.install();
  await leave(page);
  await page.clock.fastForward("16:00");
  await page.goto(path);
  await expectNoFiles(page);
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

test("while the gate is closed nothing is kept", async ({ page }) => {
  await arrange(page, { synthStart: false });
  await leave(page);
  await page.goto(path);
  await expect(savedOffer(page, "Sample Mail")).toBeVisible();
  await page.waitForTimeout(500);
  await expect(attached(page, "open-invoices.csv")).toHaveCount(0);
});
