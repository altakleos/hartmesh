import { expect, test } from "@playwright/test";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const attachName = /^Attach a file and ask about it/;
const typeName = /^Type a question/;
const voiceName = /^Say it out loud/;

test(
  "the first chat offers actions using the person's own material",
  { tag: "@phone" },
  async ({ page, hasTouch }) => {
    mockLangGraphAPI(page, { features: { firstPage: true } });
    await page.addInitScript(() => {
      class Recognition {
        onstart?: () => void;
        onend?: () => void;
        start() {
          document.body.dataset.didStartVoice = "true";
          this.onstart?.();
        }
        abort() {
          this.stop();
        }
        stop() {
          this.onend?.();
        }
      }
      Object.defineProperty(window, "SpeechRecognition", {
        value: Recognition,
        configurable: true,
      });
    });
    await page.goto("/workspace/chats/new");
    await expect(
      page.getByRole("heading", { name: "New chat", exact: true }),
    ).toBeVisible();
    const attach = page.getByRole("button", { name: attachName });
    const voice = page.getByRole("button", { name: voiceName });
    const type = page.getByRole("button", { name: typeName });

    if (hasTouch) await attach.tap();
    else await attach.click();
    await expect(
      page.getByRole("dialog", { name: "Attach a file" }),
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(attach).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(voice).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("body")).toHaveAttribute(
      "data-did-start-voice",
      "true",
    );
    await type.press("Enter");
    await expect(page.getByRole("textbox", { name: "Message" })).toBeFocused();
    await expect(page.getByRole("textbox", { name: "Message" })).toHaveValue(
      "",
    );
  },
);

test(
  "hides voice when this browser cannot record and remembers a completed reply",
  { tag: "@phone" },
  async ({ page }) => {
    let stored = false;
    mockLangGraphAPI(page, { features: { firstPage: true } });
    await page.addInitScript(() => {
      Object.defineProperty(window, "SpeechRecognition", {
        value: undefined,
        configurable: true,
      });
      Object.defineProperty(window, "webkitSpeechRecognition", {
        value: undefined,
        configurable: true,
      });
    });
    await page.addInitScript(() => {
      document.cookie = "csrf_token=test-csrf; path=/";
    });
    await page.route("**/api/v1/auth/preferences", (route) => {
      expect(route.request().headers()["x-expected-user-id"]).toBeTruthy();
      if (route.request().method() === "PATCH") {
        expect(route.request().headers()["x-csrf-token"]).toBe("test-csrf");
        expect(route.request().postDataJSON()).toEqual({
          first_reply_completed: true,
        });
        stored = true;
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({ json: { first_reply_completed: stored } });
    });

    await page.goto("/workspace/chats/new");
    const greeting = page.getByRole("heading", { name: /^Welcome/ });
    await expect(greeting).toBeVisible();
    await expect(page.getByRole("button", { name: attachName })).toBeVisible();
    await expect(page.getByRole("button", { name: voiceName })).toHaveCount(0);
    await page
      .getByRole("textbox", { name: "Message" })
      .fill("Review the schedule.");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(
      page.getByText("Hello from DeerFlow!", { exact: true }),
    ).toBeVisible();
    await expect.poll(() => stored).toBe(true);

    // The greeting is over; the rows stay for as long as the server sends them.
    const greeted = async () => {
      await expect(
        page.getByRole("heading", { name: "New chat", exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: attachName }),
      ).toBeVisible();
      await expect(greeting).toHaveCount(0);
    };
    await page.goto("/workspace/chats/new");
    await greeted();
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await greeted();
  },
);

test.describe("without scripts", () => {
  test.use({ javaScriptEnabled: false });
  test(
    "the new chat document contains an editable composer",
    { tag: "@phone" },
    async ({ page }) => {
      await page.goto("/workspace/chats/new");
      await expect(
        page.getByRole("button", { name: /the menu/ }),
      ).toBeVisible();
      await expect(
        page.getByRole("heading", { name: "New chat", exact: true }),
      ).toBeVisible();
      await expect(page.getByText("Getting HartMesh ready…")).toBeVisible();
      await expect(page.getByTestId("model-availability")).toHaveCount(0);
      await expect(
        page.getByText("Files are not available right now.", { exact: false }),
      ).toHaveCount(0);
      const box = page.getByRole("textbox", { name: "Message" });
      expect((await box.boundingBox())!.width).toBeGreaterThan(280);
      await box.fill("Draft on a slow connection");
      await expect(box).toHaveValue("Draft on a slow connection");
      const send = page.getByRole("button", { name: "Send", exact: true });
      await expect(send).toBeDisabled();
      await expect(send).toHaveAccessibleDescription(/You can start typing/);
      await expect(page.getByTestId("new-chat-starters")).toHaveCount(0);
    },
  );
});

test(
  "shows reply text while the formatted message renderer loads",
  { tag: "@phone" },
  async ({ page }) => {
    const markdown = [
      "Restocking summary",
      "",
      "| Item | Count |",
      "| --- | --- |",
      "| Bolts | 14 |",
      "",
      "The total is $$x^2+2$$.",
      "",
      "```js",
      "const count = 14;",
      "```",
    ].join("\n");
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Stock levels",
          messages: [
            {
              type: "human",
              id: "question",
              content: "Show the counts and formula.",
            },
            { type: "ai", id: "formatted-reply", content: markdown },
          ],
        },
      ],
    });
    const conversation = `/workspace/chats/${MOCK_THREAD_ID}`;
    // Find the renderer's hashed script through an ordinary navigation.
    const [renderer] = await Promise.all([
      page.waitForResponse(async (response) => {
        if (
          !response.ok() ||
          response.request().resourceType() !== "script" ||
          !new URL(response.url()).pathname.includes("/_next/static/chunks/")
        ) {
          return false;
        }
        return (await response.text()).includes(
          "conversation-file-import-receipt",
        );
      }),
      page.goto(conversation, { waitUntil: "domcontentloaded" }),
    ]);
    const table = page.getByRole("table");
    await expect(table.getByText("Bolts")).toBeVisible();

    let rendererRequested = false;
    let release!: () => void;
    const releaseRenderer = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(renderer.url(), async (route) => {
      rendererRequested = true;
      await releaseRenderer;
      await route.continue();
    });

    try {
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect.poll(() => rendererRequested).toBe(true);
      await expect(page.getByText(/\| Item \| Count \|/)).toBeVisible();
      await expect(table).toHaveCount(0);
    } finally {
      release();
    }
    await expect(table.getByText("Bolts")).toBeVisible();
    await expect(page.locator(".katex").first()).toBeVisible();
    await expect(
      page.locator("pre").filter({ hasText: "const count = 14;" }).first(),
    ).toBeVisible();
  },
);
