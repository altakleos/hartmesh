import { expect, test, type Locator, type Page } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import { mockLangGraphAPI } from "../e2e/utils/mock-api";

const thread = "11111111-1111-1111-1111-111111111111";
const artifact = "/mnt/user-data/outputs/report.txt";
const capacity = 7 * 1024 * 1024;
const support = enUS.agentInstances.providerFallback;

async function expectFullStorage(
  page: Page,
  routePath: string,
  action: () => Promise<void>,
) {
  const [response] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname === routePath,
    ),
    action(),
  ]);

  expect(response.status()).toBe(507);
  const body = await response.json();
  expect(body).toEqual({ reason: "files-full", detail: expect.any(String) });
  await expect(page.getByText(body.detail, { exact: true })).toHaveCount(0);
}

test.beforeEach(async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: thread,
        title: "Draft checklist",
        artifacts: [artifact],
        messages: [
          { type: "human", id: "question", content: "Make a checklist." },
          {
            type: "ai",
            id: "reply",
            content: "The checklist is attached.",
            tool_calls: [
              {
                id: "returned-file",
                name: "present_files",
                args: { filepaths: [artifact] },
              },
            ],
          },
        ],
      },
    ],
  });
  await page.route("**/api/plugins", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        storage_spaces: {
          enabled: true,
          state: "ready",
          reason: null,
          own: "ready",
          user_spaces: true,
        },
      },
    }),
  );
  await page.unroute("**/api/threads/*/files");

  await page.goto(`/workspace/chats/${thread}`);
});

function press(target: Locator, hasTouch: boolean) {
  return hasTouch ? target.tap() : target.click();
}

async function openFile(page: Page, hasTouch: boolean) {
  await press(
    page.getByRole("button", { name: /^Open report\.txt,/ }),
    hasTouch,
  );
}

test("saving to full storage shows the save sentence @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await openFile(page, hasTouch);
  await expectFullStorage(page, `/api/threads/${thread}/files`, () =>
    press(
      page.getByRole("button", { name: "Save to My files", exact: true }),
      hasTouch,
    ),
  );
  await expect(page.getByText(enUS.files.saveFull(support))).toBeVisible();
});

test("sharing to full storage shows the sharing sentence @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  await openFile(page, hasTouch);
  await press(
    page.getByRole("button", { name: "More for this file" }),
    hasTouch,
  );
  const menu = page.getByRole("dialog", { name: "report.txt", exact: true });
  await expect(menu).toBeVisible();
  await menu.evaluate(async (element) => {
    await Promise.allSettled(
      element.getAnimations().map((animation) => animation.finished),
    );
  });
  await expectFullStorage(page, "/api/shared/publish", () =>
    press(menu.getByRole("button", { name: /^Share with everyone/ }), hasTouch),
  );
  await expect(page.getByText(enUS.shared.full(support))).toBeVisible();
});

test("uploading to full storage keeps the draft and shows the upload sentence @workspace-smoke", async ({
  page,
  hasTouch,
}) => {
  const composer = page.getByRole("textbox", { name: "Message" });
  await composer.fill("Keep this draft.");
  await page.getByLabel("Upload files").setInputFiles({
    name: "large.txt",
    mimeType: "text/plain",
    buffer: Buffer.alloc(capacity, 0x71),
  });
  await expectFullStorage(page, `/api/threads/${thread}/uploads`, () =>
    press(page.getByRole("button", { name: "Send", exact: true }), hasTouch),
  );
  await expect(
    page.getByText(enUS.uploads.filesFull("large.txt", support)),
  ).toBeVisible();
  await expect(composer).toHaveValue("Keep this draft.");
});
