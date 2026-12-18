import { expect, test, type Page } from "@playwright/test";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

const title = "Delivery arrangements";
const conversationPath = `/workspace/chats/${MOCK_THREAD_ID}`;

async function openConversation(page: Page) {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title,
        messages: [
          {
            type: "human",
            id: "question",
            content: "When does the delivery arrive?",
          },
          {
            type: "ai",
            id: "answer",
            content: "The delivery arrives on Thursday.",
          },
        ],
      },
    ],
  });
  await page.route(`**/api/langgraph/threads/${MOCK_THREAD_ID}`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          json: {
            thread_id: MOCK_THREAD_ID,
            owner_user_id: "default",
            agent_instance: null,
            metadata: {},
            values: { title },
            status: "idle",
          },
        })
      : route.fallback(),
  );
  await page.goto(conversationPath);
  await expect(
    page.getByText("The delivery arrives on Thursday."),
  ).toBeVisible();
}

test.use({ reducedMotion: "reduce" });

test(
  "dismissing a delete question returns keyboard focus to its menu opener",
  { tag: "@phone" },
  async ({ page }) => {
    await openConversation(page);
    for (const name of ["More for this conversation", title]) {
      const opener = page.getByRole("button", { name, exact: true });
      for (const action of ["Cancel", "Escape", "Close"]) {
        await opener.press("Enter");
        await page
          .getByRole("button", { name: "Delete conversation…" })
          .press("Enter");
        const question = page.getByRole("alertdialog", {
          name: "Delete conversation?",
        });
        await expect(
          question.getByRole("button", { name: "Cancel" }),
        ).toBeFocused();
        if (action === "Escape") await page.keyboard.press("Escape");
        else
          await question
            .getByRole("button", { name: action, exact: true })
            .press("Enter");
        await expect(question).toHaveCount(0);
        await expect(opener).toBeFocused();
        await expect
          .poll(() =>
            opener.evaluate(
              (element) =>
                element.matches(":focus-visible") &&
                getComputedStyle(element).outlineStyle === "solid" &&
                parseFloat(getComputedStyle(element).outlineWidth) > 0,
            ),
          )
          .toBe(true);
      }
    }
  },
);

test("deleting the open conversation focuses the new message box", async ({
  page,
}) => {
  await openConversation(page);
  await page
    .getByRole("button", { name: "More for this conversation" })
    .press("Enter");
  await page
    .getByRole("button", { name: "Delete conversation…" })
    .press("Enter");
  const confirm = page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Delete", exact: true });
  // The task destination check temporarily disables the destructive action.
  await expect(confirm).toBeEnabled();
  await confirm.press("Enter");
  await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
  await expect(page.getByRole("textbox", { name: "Message" })).toBeFocused();
});

test(
  "New chat and a conversation have one main and a working keyboard skip link",
  { tag: "@phone" },
  async ({ page }) => {
    await openConversation(page);
    for (const path of [conversationPath, "/workspace/chats/new"]) {
      await page.goto(path);
      const composer = page.getByRole("textbox", { name: "Message" });
      await expect(composer).toBeVisible();
      await expect(page.locator("main")).toHaveCount(1);
      await page
        .getByRole("link", { name: "Skip to the message box" })
        .press("Enter");
      await expect(composer).toBeFocused();
    }
  },
);
