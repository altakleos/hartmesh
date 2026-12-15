import { expect, test, type Page } from "@playwright/test";

import { synthDetail, SYNTH_ID } from "../fixtures/synth";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const conversationPath = `/workspace/chats/${MOCK_THREAD_ID}`;
const longTitle = "Planning notes: " + "ABCDE ".repeat(19);
const file = "sandbox:/mnt/user-data/outputs/equipment.csv";
const more = (page: Page) =>
  page.getByRole("button", { name: "More for this conversation" });
const header = (page: Page) => page.getByTestId("conversation-header");

async function setup(page: Page, title = longTitle) {
  mockLangGraphAPI(page, {
    features: { mcpTasksEnabled: true, browserControlEnabled: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title,
        messages: [
          {
            type: "human",
            id: "request",
            content: "Count the equipment in the north room.",
          },
          { type: "ai", id: "answer", content: "The inventory is ready." },
        ],
        artifacts: [file],
      },
    ],
  });
}

test("@phone a long title, transcript and controls fit the fixed conversation bar", async ({
  page,
}) => {
  expect(longTitle.length).toBe(130);
  await setup(page);
  await page.goto(conversationPath);
  const title = header(page).getByRole("button", { name: longTitle });
  await expect(title).toBeVisible();
  for (const width of [320, 360, 375, 768, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await expect
      .poll(
        async () =>
          page.evaluate(() => {
            const bar = document.querySelector(
              '[data-testid="conversation-header"]',
            );
            const title = bar?.querySelector(
              'button[aria-haspopup="dialog"] span',
            );
            const message = Array.from(
              document.querySelectorAll(
                "main [data-testid='main-message-list'] *",
              ),
            ).find(
              (node) =>
                node.childElementCount === 0 &&
                node.textContent === "Count the equipment in the north room.",
            );
            if (!bar || !title || !message) return false;
            const frame = bar.getBoundingClientRect();
            const label = title.getBoundingClientRect();
            return (
              frame.height === 56 &&
              label.height > 0 &&
              label.height < 30 &&
              label.right <= frame.right &&
              message.getBoundingClientRect().top >= frame.bottom &&
              [...bar.querySelectorAll("button, a")].every((control) => {
                const bounds = control.getBoundingClientRect();
                return (
                  !bounds.width ||
                  (bounds.left >= frame.left && bounds.right <= frame.right)
                );
              })
            );
          }),
        { message: `the bar fits at ${width} CSS pixels` },
      )
      .toBe(true);
  }
  await page.setViewportSize({ width: 360, height: 640 });
  expect(
    await header(page)
      .getByRole("button")
      .or(header(page).getByRole("link"))
      .count(),
  ).toBeLessThanOrEqual(4);
  await expect(header(page).getByText(/context|tokens/i)).toHaveCount(0);

  await title.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("dialog").getByRole("heading", { name: longTitle }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(title).toBeFocused();
  await more(page).focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("dialog").getByRole("heading", { name: longTitle }),
  ).toBeVisible();
  const rows = page
    .getByRole("dialog")
    .locator("button:not([data-slot=dialog-close])");
  const visited = new Set<string>();
  const count = await rows.count();
  for (let i = 0; i <= count; i++) {
    const text = await page.locator(":focus").textContent();
    if (text) visited.add(text);
    await page.keyboard.press("Tab");
  }
  for (const row of await rows.allTextContents())
    expect(visited.has(row)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(more(page)).toBeFocused();
});

test("@phone an empty rename keeps the named field focused", async ({
  page,
}) => {
  await setup(page, "Equipment count");
  await page.goto(conversationPath);
  await expect(
    header(page).getByRole("button", { name: "Equipment count" }),
  ).toBeVisible();
  await more(page).click();
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Rename this conversation" });
  const field = dialog.getByRole("textbox", { name: "Name" });
  await expect(field).toHaveValue("Equipment count");
  await field.clear();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog.getByRole("alert")).toHaveText(
    "Type a name for this conversation.",
  );
  await expect(field).toBeFocused();
  await field.fill("Updated equipment count");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(
    header(page).getByRole("button", { name: "Updated equipment count" }),
  ).toBeVisible();
});

test("@phone the title and all controls still fit when the file panel opens", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await setup(page, "Warehouse count for Friday");
  await page.goto(conversationPath);
  await header(page).getByRole("button", { name: "Files 1" }).click();
  await expect(
    page.locator("#artifacts").getByText("equipment.csv"),
  ).toBeVisible();
  await expect(
    header(page).getByRole("button", { name: "Warehouse count for Friday" }),
  ).toBeVisible();
  await more(page).click({ trial: true });
  const clipping = await header(page).evaluate((bar) => {
    const box = bar.getBoundingClientRect();
    return [...bar.querySelectorAll("button, a")].filter((control) => {
      const rect = control.getBoundingClientRect();
      return rect.width && (rect.left < box.left || rect.right > box.right);
    }).length;
  });
  expect(clipping).toBe(0);
});

test("@phone a shared synth's people button responds across its whole target", async ({
  page,
}) => {
  const account = "default";
  const other = "peer";
  const address = "a".repeat(59) + "@example.test";
  expect(address.length).toBe(72);
  const synth = synthDetail({ owner_id: account, name: "Research analyst" });
  mockLangGraphAPI(page, {
    features: { agentInstancesEnabled: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Warehouse count",
        agent_instance: {
          id: SYNTH_ID,
          name: synth.name,
          status: "active",
          requester_id: account,
        },
        messages: [
          { type: "human", id: "question", content: "Count the equipment" },
        ],
      },
    ],
  });
  await page.route(`**/api/agent-instances/${SYNTH_ID}`, (route) =>
    route.fulfill({ json: synth }),
  );
  await page.route(
    `**/api/agent-instances/${SYNTH_ID}/conversations/${MOCK_THREAD_ID}/participants`,
    (route) =>
      route.fulfill({
        json: {
          kind: "conversation",
          requester_id: account,
          participants: [
            {
              user_id: account,
              added_by: null,
              added_at: "2026-01-15T12:00:00Z",
            },
            {
              user_id: other,
              added_by: account,
              added_at: "2026-01-16T12:00:00Z",
            },
          ],
        },
      }),
  );
  await page.route("**/api/v1/auth/users?**", (route) =>
    route.fulfill({
      json: {
        users: [{ id: other, name: null, email: address, active: true }],
      },
    }),
  );
  await page.goto(conversationPath);
  const people = header(page).getByRole("button", {
    name: "People in this conversation: 2",
  });
  for (const width of [360, 375, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await expect(people).toBeVisible();
    await expect
      .poll(
        () =>
          people.evaluate((button) => {
            const box = button.getBoundingClientRect();
            let count = 0;
            for (const x of [0.12, 0.3, 0.5, 0.7, 0.88]) {
              for (const y of [0.15, 0.5, 0.85]) {
                if (
                  button.contains(
                    document.elementFromPoint(
                      box.x + x * box.width,
                      box.y + y * box.height,
                    ),
                  )
                )
                  count++;
              }
            }
            return { count, tallEnough: box.height >= 44 };
          }),
        { message: `the entire people button is pressable at ${width}px` },
      )
      .toEqual({ count: 15, tallEnough: true });
    expect(await header(page).getByRole("button").count()).toBeLessThanOrEqual(
      4,
    );
    await people.click();
    const dialog = page.getByRole("dialog", {
      name: "People in this conversation",
    });
    await expect(dialog.getByText(address)).toBeVisible();
    await expect(dialog.getByText(/\(you\)$/)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(people).toBeFocused();
  }
});

test("@phone sharing keeps its Undo action available with the conversation menu open", async ({
  page,
}) => {
  await setup(page, "Warehouse count");
  const id = "c".repeat(32);
  const receipt = "e".repeat(64);
  let published = false;
  let undo: unknown;
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        shared_conversations: {
          version: 1,
          operations: ["publish", "read", "continue"],
        },
      },
    }),
  );
  await page.route(`**/api/langgraph/threads/${MOCK_THREAD_ID}`, (route) =>
    route.fulfill({
      json: {
        thread_id: MOCK_THREAD_ID,
        owner_user_id: "default",
        agent_instance: null,
        metadata: {},
        values: { title: "Warehouse count" },
        status: "idle",
      },
    }),
  );
  await page.route("**/api/shared-conversations/mine?thread_id=*", (route) =>
    route.fulfill({
      json: {
        conversations: published
          ? [
              {
                thread_id: MOCK_THREAD_ID,
                publication_id: id,
                published_at: "2026-10-01T16:00:00Z",
                can_remove: true,
                current: true,
              },
            ]
          : [],
      },
    }),
  );
  await page.route("**/api/shared-conversations/draft?**", (route) =>
    route.fulfill({
      json: {
        title: "Warehouse count",
        snapshot: "d".repeat(64),
        message_count: 2,
        files: [],
        already_shared: published,
        publication_id: published ? id : null,
      },
    }),
  );
  await page.route("**/api/shared-conversations", (route) => {
    published = true;
    return route.fulfill({
      status: 201,
      json: {
        publication_id: id,
        already_shared: false,
        created_publication_ids: [id],
        undo_receipt: receipt,
      },
    });
  });
  await page.route(`**/api/shared-conversations/${id}/undo`, (route) => {
    undo = route.request().postDataJSON();
    published = false;
    return route.fulfill({
      json: { removed_publication_ids: [id], retained: [] },
    });
  });
  await page.goto(conversationPath);
  await expect(
    header(page).getByRole("button", { name: "Warehouse count" }),
  ).toBeVisible();
  await more(page).click();
  await page
    .getByRole("button", { name: /Share conversation with everyone…/ })
    .click();
  const confirmation = page.getByRole("dialog", {
    name: "Share conversation with everyone",
  });
  await confirmation
    .getByRole("button", { name: "Share", exact: true })
    .click();
  const notice = page.locator("[data-sonner-toast]").filter({
    hasText:
      "Shared with everyone at the company, in Company shared, under Shared conversations.",
  });
  await expect(notice).toBeVisible();
  await page.waitForTimeout(10_000);
  await expect(notice).toBeVisible();
  await more(page).click();
  const menu = page.getByRole("dialog", { name: "Warehouse count" });
  await expect(
    menu.getByRole("button", { name: /Stop sharing this conversation/ }),
  ).toBeVisible();
  await notice.getByRole("button", { name: "Undo" }).click();
  await expect
    .poll(() => undo)
    .toEqual({ publication_ids: [id], undo_receipt: receipt });
  await expect(menu).toBeVisible();
  await expect(
    menu.getByRole("button", { name: /Share conversation with everyone…/ }),
  ).toBeVisible();
  const stopped = "No longer shared. Nobody else can open the copy now.";
  await expect(
    page.locator("p").getByText(stopped, { exact: true }),
  ).toBeVisible();
  await expect(
    page.locator('[role="status"]').filter({ hasText: stopped }),
  ).toHaveText(stopped);
});
