import { expect, test, type Page } from "@playwright/test";

import type { SynthDetail } from "../../src/core/agent-instances/synths";
import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";
import { workInstance } from "../fixtures/agent-work";

import { openConversationMenu } from "./utils/conversation-menu";
import {
  mockLangGraphAPI,
  MOCK_THREAD_ID,
  MOCK_THREAD_ID_2,
} from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

/** Two weeks after the sample copies were made, so that their day has no year. */
const weeksAfterTheCopies = (page: Page) =>
  page.clock.setFixedTime(new Date("2026-10-15T12:00:00Z"));

const publication = "7".repeat(32);
const member = {
  path: "report.pdf",
  shared_path: "Conversations/Release/files/report.pdf",
  publication_id: "9".repeat(32),
  size: 17,
  sha256: "e".repeat(64),
  available: true,
  also_named: ["other/report.pdf"],
};
const summary = {
  publication_id: publication,
  title: "Inventory handover",
  publisher: "Sam",
  publisher_id: "publisher-sam",
  published_at: "2026-10-01T04:00:00Z",
};
const snapshot = {
  ...summary,
  with: { kind: "employee", id: "employee", name: "Maya" },
  answerer: { kind: "assistant" },
  messages: [
    { type: "human", content: "Please check the inventory." },
    { type: "ai", content: "The count is complete." },
  ],
  files: [
    member,
    {
      ...member,
      path: "missing.pdf",
      available: false,
      shared_path: null,
      publication_id: null,
      also_named: [],
    },
  ],
  transcript: {
    ...member,
    publication_id: "8".repeat(32),
    path: "transcript.md",
    shared_path: "Conversations/Release/transcript.md",
  },
  can_remove: true,
};
const collected = (suffix: string, marked: boolean) => ({
  name: suffix,
  path: suffix,
  kind: "file",
  modified: 1712500000,
  size: 10,
  url: "/api/shared/" + suffix,
  can_remove: false,
  published_by: "Sam",
  published_at: summary.published_at,
  ...(marked ? { snapshot_publication_id: publication } : {}),
});
async function setup(page: Page, supports = true, emptyThread = false) {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: summary.title,
        messages: emptyThread
          ? []
          : [{ id: "src-one", type: "human", content: "Hello" }],
      },
      {
        thread_id: MOCK_THREAD_ID_2,
        title: summary.title,
        messages: [
          {
            type: "human",
            id: "copied",
            content: "Copied beginning",
            additional_kwargs: {
              shared_history: { publication_id: publication },
            },
          },
          {
            type: "ai",
            id: "end",
            content: "Copied ending",
            additional_kwargs: {
              shared_history: { publication_id: publication },
            },
          },
        ],
      },
    ],
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        ...(supports
          ? {
              shared_conversations: {
                version: 1,
                operations: ["publish", "read", "continue"],
              },
            }
          : {}),
        agents_api: { enabled: true },
        agent_instances: { enabled: false },
        branding: { company_name: "Example Services Co." },
        file_browser: {
          versions: [1],
          storage_mode: "ordinary",
          operations: {
            personal: ["select", "folder"],
            shared: ["select", "folder"],
            agent: [],
          },
        },
        storage_spaces: {
          enabled: false,
          state: "off",
          reason: null,
          own: "ready",
          user_spaces: false,
        },
      },
    }),
  );
  const rows = [collected("report.pdf", true), collected("ordinary.md", false)];
  await page.route("**/api/shared", (route) =>
    route.fulfill({
      json: { files: rows, truncated: false, count: rows.length },
    }),
  );
  await page.route("**/api/file-browser/v1/shared/folder?**", (route) =>
    route.fulfill({ json: { files: rows, truncated: false } }),
  );
  await page.route("**/api/shared-conversations", (route) =>
    route.fulfill({
      json: {
        conversations: [summary],
        truncated: true,
        next_before: publication,
      },
    }),
  );
  await page.route("**/api/shared-conversations?before=*", (route) =>
    route.fulfill({
      json: {
        conversations: [
          { ...summary, publication_id: "older", title: "Previous snapshot" },
        ],
        truncated: false,
        next_before: null,
      },
    }),
  );
  await page.route("**/api/shared-conversations/" + publication, (route) =>
    route.fulfill({ json: snapshot }),
  );
  await page.route(
    "**/api/langgraph/threads/" + MOCK_THREAD_ID,
    async (route) => {
      // This test supplies the actual Gateway owner and instance fields used by the header.
      await route.fulfill({
        json: {
          thread_id: MOCK_THREAD_ID,
          agent_instance: null,
          owner_user_id: "default",
          metadata: {},
          values: { title: summary.title },
          status: "idle",
          created_at: summary.published_at,
          updated_at: summary.published_at,
        },
      });
    },
  );
}
for (const view of ["browser", "classic"]) {
  test(`Shared conversations and unmarked files in ${view}`, async ({
    page,
  }) => {
    await setup(page);
    await page.goto("/workspace/files?tab=shared&view=" + view);
    const shortcut = page.getByRole("tabpanel").getByRole("link", {
      name: /^Shared conversations/,
    });
    await expect(shortcut).toHaveText("Shared conversations");
    await expect(
      page.getByText("ordinary.md", { exact: true }).first(),
    ).toBeVisible();
    await expect(page.getByText("report.pdf", { exact: true })).toHaveCount(0);
    await pressControl(page, shortcut);
    const group = page.getByRole("tabpanel");
    await expect(
      group.getByRole("link", { name: summary.title }),
    ).toBeVisible();
    await group
      .getByRole("button", { name: "Load more conversations" })
      .click();
    await expect(
      group.getByRole("link", { name: "Previous snapshot" }),
    ).toBeVisible();
    await page.goBack();
    await expect(shortcut).toBeFocused();
    const search = page
      .getByRole("searchbox")
      .or(page.getByRole("textbox", { name: /search/i }));
    await search.fill("inventory handover");
    await expect(
      group.getByRole("link", { name: summary.title }),
    ).toBeVisible();
    await expect(
      group.getByRole("link", { name: "Previous snapshot" }),
    ).toHaveCount(0);
    await group.getByRole("link", { name: summary.title }).click();
    await expect(
      page.getByRole("heading", { name: summary.title }),
    ).toBeVisible();
    await expect(page.getByText("The count is complete.")).toBeVisible();
    await expect(
      page.getByText("No longer shared", { exact: true }),
    ).toBeVisible();
    await expect(page.getByText(/will answer, not Maya/)).toBeVisible();
    await expect(page.getByText("Transcript", { exact: true })).toHaveCount(0);
    await expect(
      page.getByRole("link", { name: /report\.pdf/ }),
    ).toHaveAttribute(
      "href",
      "/workspace/files/conversations/" +
        publication +
        "?file=" +
        member.publication_id,
    );
    await expect(page.getByRole("link", { name: /missing\.pdf/ })).toHaveCount(
      0,
    );
  });
}
test("an open reader follows its selected member links after replacement", async ({
  page,
  context,
}) => {
  await setup(page);
  await page.goto("/workspace/files/conversations/" + publication);
  const row = page.getByRole("listitem").filter({
    has: page.getByText("report.pdf", { exact: true }),
  });
  await expect(row.getByRole("link", { name: /report\.pdf/ })).toBeVisible();
  const href = `/api/shared-conversations/${publication}/members/${member.publication_id}`;
  await context.route(
    (url) => url.pathname === href,
    (route) =>
      route.fulfill({
        status: 410,
        json: {
          detail:
            "This file is no longer available in this shared conversation.",
        },
      }),
  );
  const preview = page.waitForResponse(
    (r) => new URL(r.url()).pathname === href,
  );
  await row.getByRole("link", { name: /report\.pdf/ }).click();
  const response = await preview;
  expect(response.status()).toBe(410);
  expect(new URL(response.url()).searchParams.get("download")).toBeNull();
  expect(await response.text()).toContain("no longer available");
  const download = page.getByRole("link", { name: "Download", exact: true });
  await expect(download).toHaveAttribute("href", href + "?download=true");
  const refused = await download.evaluate(async (link) => {
    const response = await fetch((link as HTMLAnchorElement).href);
    return { status: response.status, text: await response.text() };
  });
  expect(refused.status).toBe(410);
  expect(refused.text).toContain("no longer available");
});

test("earlier Gateway leaves raw files available", async ({ page }) => {
  await setup(page, false);
  let snapshotReads = 0;
  page.on("request", (request) => {
    if (request.url().includes("/api/shared-conversations")) snapshotReads++;
  });
  await page.goto("/workspace/files?tab=shared&view=classic");
  await page.getByRole("searchbox").fill("report.pdf");
  await expect(page.getByText("report.pdf", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Shared conversations" }),
  ).toHaveCount(0);
  expect(snapshotReads).toBe(0);
});
test("retired manifest discloses only its byline", async ({ page }) => {
  await setup(page);
  await page.route("**/api/shared-conversations/" + publication, (r) =>
    r.fulfill({
      status: 410,
      json: {
        detail: {
          code: "snapshot_removed",
          publisher: "Sam",
          published_at: summary.published_at,
        },
      },
    }),
  );
  await page.goto("/workspace/files/conversations/" + publication);
  await expect(
    page.getByText(
      /Sam shared it on .*It has since been removed from Company shared/,
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("main").getByText(summary.title, { exact: true }),
  ).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Continue with/ })).toHaveCount(
    0,
  );
});

test("a current or older shared copy is visible when a chat reloads @phone @workspace-smoke", async ({
  page,
}) => {
  await weeksAfterTheCopies(page);
  await setup(page);
  let current = true;
  let hasCopy = true;
  let releaseRead!: () => void;
  const firstRead = new Promise<void>((resolve) => {
    releaseRead = resolve;
  });
  await page.route(
    "**/api/shared-conversations/mine?thread_id=*",
    async (route) => {
      await firstRead;
      await route.fulfill({
        json: {
          conversations: hasCopy
            ? [
                {
                  thread_id: MOCK_THREAD_ID,
                  publication_id: publication,
                  published_at: "2026-10-01T16:00:00Z",
                  can_remove: true,
                  current,
                },
              ]
            : [],
        },
      });
    },
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  const open = page.getByRole("link", { name: "Open the copy" });
  await expect(page.getByTestId("conversation-more")).toBeVisible();
  await expect(open).toHaveCount(0);
  releaseRead();
  await expect(open).toHaveAttribute(
    "href",
    "/workspace/files/conversations/" + publication,
  );
  await expect(
    page.getByText("A copy is shared with everyone at the company.", {
      exact: true,
    }),
  ).toBeVisible();
  current = false;
  await page.reload();
  await expect(open).toBeVisible();
  await expect(
    page.getByText(
      /A copy is shared with everyone at the company, as this conversation was on Oct 1\. Later messages are not in it\./,
    ),
  ).toBeVisible();
  hasCopy = false;
  await page.reload();
  await expect(page.getByTestId("conversation-more")).toBeVisible();
  await expect(open).toHaveCount(0);
});

test("stopping a shared conversation keeps the confirmation on the open chat @phone @workspace-smoke", async ({
  page,
}) => {
  await weeksAfterTheCopies(page);
  await setup(page);
  let removed = false;
  let deletes = 0;
  await page.route("**/api/shared-conversations/mine?thread_id=*", (route) =>
    route.fulfill({
      json: {
        conversations: removed
          ? []
          : [
              {
                thread_id: MOCK_THREAD_ID,
                publication_id: publication,
                published_at: "2026-10-01T16:00:00Z",
                can_remove: true,
                current: false,
              },
            ],
      },
    }),
  );
  await page.route("**/api/shared-conversations/" + publication, (route) => {
    if (route.request().method() === "DELETE") {
      deletes++;
      removed = true;
      return route.fulfill({ json: { retained: [] } });
    }
    return route.fulfill({
      status: 410,
      json: {
        detail: {
          code: "snapshot_removed",
          publisher: "Sam",
          published_at: summary.published_at,
        },
      },
    });
  });
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  const open = page.getByRole("link", { name: "Open the copy" });
  await expect(open).toBeVisible();
  const copyAddress = await open.getAttribute("href");
  await openConversationMenu(page);
  const stop = page.getByRole("button", {
    name: /Stop sharing this conversation.*since Oct 1/,
  });
  await expect(stop).toBeVisible();
  await stop.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("alertdialog", {
    name: "Stop sharing this conversation",
  });
  const confirm = dialog.getByRole("button", {
    name: "Stop sharing this conversation",
    exact: true,
  });
  await expect(confirm).toBeVisible();
  await confirm.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("conversation-more")).toBeFocused();
  await expect(
    page
      .getByText("No longer shared. Nobody else can open the copy now.")
      .filter({ visible: true })
      .last(),
  ).toBeVisible();
  await expect(open).toHaveCount(0);
  expect(deletes).toBe(1);
  expect(copyAddress).toBeTruthy();
  await page.goto(copyAddress!);
  await expect(
    page.getByText(
      /Sam shared it on .*It has since been removed from Company shared\./,
    ),
  ).toBeVisible();
});

test("sharing the conversation again replaces the earlier copy without Undo @phone @workspace-smoke", async ({
  page,
}) => {
  await weeksAfterTheCopies(page);
  await setup(page);
  let published = false;
  const date = "2026-10-01T16:00:00Z";
  const next = "8".repeat(32);
  const writes: unknown[] = [];
  await page.route("**/api/shared-conversations/mine?thread_id=*", (route) =>
    route.fulfill({
      json: {
        conversations: [
          {
            thread_id: MOCK_THREAD_ID,
            publication_id: published ? next : publication,
            published_at: date,
            can_remove: true,
            current: published,
          },
        ],
      },
    }),
  );
  await page.route("**/api/shared-conversations/draft?**", (route) =>
    route.fulfill({
      json: {
        title: summary.title,
        snapshot: "a".repeat(64),
        message_count: 3,
        files: [member],
        already_shared: false,
        publication_id: null,
        replaces: { publication_id: publication, published_at: date },
      },
    }),
  );
  await page.route("**/api/shared-conversations", (route) => {
    if (route.request().method() === "POST") {
      writes.push(route.request().postDataJSON());
      published = true;
      return route.fulfill({
        status: 201,
        json: {
          publication_id: next,
          already_shared: false,
          created_publication_ids: [next],
          undo_receipt: "b".repeat(64),
        },
      });
    }
    return route.fulfill({
      json: {
        conversations: [
          { ...summary, publication_id: published ? next : publication },
        ],
        truncated: false,
        next_before: null,
      },
    });
  });
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await expect(page.getByRole("link", { name: "Open the copy" })).toBeVisible();
  await openConversationMenu(page);
  const replace = page.getByRole("button", {
    name: /Share the conversation as it is now.*Replaces the copy shared on Oct 1/,
  });
  await expect(replace).toBeVisible();
  await replace.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", {
    name: "Share conversation with everyone",
  });
  await expect(
    dialog.getByText(
      "The copy shared on Oct 1 is removed, so its address stops working.",
    ),
  ).toBeVisible();
  await expect(dialog.getByText("What is shared")).toBeVisible();
  const share = dialog.getByRole("button", { name: "Share", exact: true });
  await expect(share).toBeEnabled();
  await share.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(
    page.getByRole("link", { name: "Open the copy" }),
  ).toHaveAttribute("href", "/workspace/files/conversations/" + next);
  await expect(
    page.getByRole("button", { name: "Undo", exact: true }),
  ).toHaveCount(0);
  await openConversationMenu(page);
  await expect(replace).toHaveCount(0);
  expect(writes).toEqual([
    { thread_id: MOCK_THREAD_ID, snapshot: "a".repeat(64) },
  ]);
  const collection = await page.evaluate(async () =>
    (await fetch("/api/shared-conversations")).json(),
  );
  expect(collection.conversations).toEqual([
    { ...summary, publication_id: next },
  ]);
});

test("the Chats list marks copies and explains that deleting a chat keeps the copy @phone @workspace-smoke", async ({
  page,
}) => {
  await setup(page);
  let refused = false;
  await page.route("**/api/shared-conversations/mine", (route) =>
    refused
      ? route.fulfill({ status: 503, json: { detail: "Internal read error" } })
      : route.fulfill({
          json: {
            conversations: [
              {
                thread_id: MOCK_THREAD_ID,
                publication_id: publication,
                published_at: summary.published_at,
                can_remove: true,
              },
            ],
          },
        }),
  );
  const row = (id: string) =>
    page.locator("[data-chat-list-row]").filter({
      has: page.locator(`a[href="/workspace/chats/${id}"]`),
    });
  await page.goto("/workspace/chats");
  const marked = row(MOCK_THREAD_ID);
  const unmarked = row(MOCK_THREAD_ID_2);
  await expect(marked).toContainText("Shared with everyone");
  await expect(unmarked).not.toContainText("Shared with everyone");
  const retained =
    "The copy shared with everyone stays in Company shared until you remove it there.";
  for (const [entry, isShared] of [
    [marked, true],
    [unmarked, false],
  ] as const) {
    const more = entry.getByRole("button", { name: /More for/ });
    await expect(more).toBeVisible();
    await more.evaluate((element) => element.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    const remove = page.getByRole("button", { name: "Delete…" });
    await expect(remove).toBeVisible();
    await remove.evaluate((element) => element.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Delete this chat?" });
    await expect(dialog).toBeVisible();
    if (isShared) await expect(dialog).toContainText(retained);
    else await expect(dialog).not.toContainText(retained);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
  }
  refused = true;
  await page.reload();
  await expect(marked).toBeVisible();
  await expect(unmarked).toBeVisible();
  await expect(
    page.getByText("Shared with everyone", { exact: true }),
  ).toHaveCount(0);
  await expect(page.getByText("Internal read error")).toHaveCount(0);
});

test("a refused conversation share keeps the dialog open with the product message @phone @workspace-smoke", async ({
  page,
}) => {
  await setup(page);
  await page.route("**/api/shared-conversations/mine?thread_id=*", (route) =>
    route.fulfill({ json: { conversations: [] } }),
  );
  await page.route("**/api/shared-conversations/draft?**", (route) =>
    route.fulfill({
      json: {
        title: summary.title,
        snapshot: "a".repeat(64),
        message_count: 2,
        files: [member],
        already_shared: false,
        publication_id: null,
      },
    }),
  );
  await page.route("**/api/shared-conversations", (route) =>
    route.fulfill({
      status: 409,
      json: {
        detail: {
          code: "finish-current-turn",
          message: "Internal conversation lease has an active run",
        },
      },
    }),
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await openConversationMenu(page);
  await page
    .getByRole("button", { name: "Share conversation with everyone…" })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Share conversation with everyone",
  });
  await dialog.getByRole("button", { name: "Share", exact: true }).click();
  await expect(dialog).toBeVisible();
  await expect(
    dialog.getByText("Wait for the reply to finish, then share."),
  ).toBeVisible();
  await expect(dialog).not.toContainText("Internal conversation lease");
});

for (const hasUndo of [true, false]) {
  test(`owner reviews frozen copy and respects Undo receipt ${hasUndo} @phone`, async ({
    page,
  }) => {
    await setup(page);
    const writes: unknown[] = [];
    await page.route("**/api/shared-conversations/draft?**", (route) =>
      route.fulfill({
        json: {
          title: summary.title,
          snapshot: "a".repeat(64),
          message_count: 2,
          files: [member],
          already_shared: false,
          publication_id: null,
        },
      }),
    );
    await page.route("**/api/shared-conversations", (route) => {
      writes.push(route.request().postDataJSON());
      return route.fulfill({
        status: 201,
        json: {
          publication_id: publication,
          already_shared: false,
          created_publication_ids: ["new-file", publication],
          undo_receipt: hasUndo ? "b".repeat(64) : null,
        },
      });
    });
    await page.route(
      "**/api/shared-conversations/" + publication + "/undo",
      (route) => {
        writes.push(route.request().postDataJSON());
        return route.fulfill({
          json: {
            removed_publication_ids: ["new-file", publication],
            retained: [],
          },
        });
      },
    );
    await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
    await openConversationMenu(page);
    await page
      .getByRole("button", { name: /Share conversation with everyone…/ })
      .click();
    const dialog = page.getByRole("dialog", {
      name: "Share conversation with everyone",
    });
    await expect(
      dialog.getByText(
        "Everyone at the company can read this copy and its files. It goes to Company shared, under Shared conversations.",
      ),
    ).toBeVisible();
    await expect(dialog).not.toContainText("Example Services Co.");
    await expect(dialog).toContainText("2 messages");
    await expect(dialog).toContainText(/outside.*Download this conversation/);
    await expect(dialog).toContainText("less than 1 KB");
    await expect(dialog).toContainText("Also named other/report.pdf");
    await page.goBack();
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(`/workspace/chats/${MOCK_THREAD_ID}`);
    await expect(page.getByTestId("conversation-more")).toBeFocused();
    expect(writes).toEqual([]);
    await openConversationMenu(page);
    const openShare = page.getByRole("button", {
      name: /Share conversation with everyone…/,
    });
    await openShare.evaluate((element) =>
      element.focus({ preventScroll: true }),
    );
    await page.keyboard.press("Enter");
    await dialog.getByRole("button", { name: "Share", exact: true }).click();
    await expect(
      page.getByText(
        "Shared with everyone at the company, in Company shared, under Shared conversations.",
      ),
    ).toBeVisible();
    expect(writes).toEqual([
      { thread_id: MOCK_THREAD_ID, snapshot: "a".repeat(64) },
    ]);
    if (hasUndo) {
      await expect(dialog).toBeHidden();
      const notice = page.locator('[data-sonner-toast][data-removed="false"]');
      await expect(notice).toHaveCSS("background-color", "rgb(28, 27, 25)");
      await expect(notice).toHaveCSS("opacity", "1");
      for (const glyph of ["[data-icon] svg", "[data-close-button] svg"]) {
        await expect(notice.locator(glyph)).toBeVisible();
        await expect(notice.locator(glyph)).toHaveCSS(
          "stroke",
          "rgb(250, 249, 246)",
        );
      }
      const send = page.getByRole("button", { name: "Send", exact: true });
      const composer = page.locator("form").filter({ has: send });
      await composer
        .getByRole("textbox", { name: "Message" })
        .fill("Check the inventory before sending.");
      await expect
        .poll(async () => {
          const [form, toast] = await Promise.all([
            composer.boundingBox(),
            notice.boundingBox(),
          ]);
          return !!form && !!toast && form.y + form.height <= toast.y;
        })
        .toBe(true);
      await send.click({ trial: true, timeout: 3000 });
      await notice.getByRole("button", { name: "Undo", exact: true }).click();
      await expect
        .poll(() => writes.at(-1))
        .toEqual({
          publication_ids: ["new-file", publication],
          undo_receipt: "b".repeat(64),
        });
    } else {
      await expect(
        page.getByRole("button", { name: "Undo", exact: true }),
      ).toHaveCount(0);
    }
  });
}
test("Continue retries the same operation, preserves returned leaf and shows a single verified history boundary", async ({
  page,
}) => {
  await setup(page);
  const requests: { request_id: string; answerer: { kind: string } }[] = [];
  await page.route(
    "**/api/shared-conversations/" + publication + "/continue",
    (route) => {
      requests.push(route.request().postDataJSON());
      if (requests.length === 1)
        return route.fulfill({ status: 503, json: { detail: "busy" } });
      return route.fulfill({
        json: {
          thread_id: MOCK_THREAD_ID_2,
          answerer: { kind: "assistant" },
          files: [
            {
              path: "report.pdf",
              status: "copied",
              attachment: {
                filename: "report (2).pdf",
                size: 17,
                virtual_path: "/mnt/user-data/uploads/report (2).pdf",
                sha256: "e".repeat(64),
              },
            },
            {
              path: "missing.pdf",
              status: "not_copied",
              reason: "no_longer_shared",
            },
          ],
        },
      });
    },
  );
  await page.route(
    "**/api/threads/" + MOCK_THREAD_ID_2 + "/shared-history",
    (r) =>
      r.fulfill({
        json: { publication_id: publication, message_ids: ["copied", "end"] },
      }),
  );
  await page.goto("/workspace/files/conversations/" + publication);
  const button = page.getByRole("button", { name: /Continue with/ });
  await button.click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "This operation could not be completed. Try again." }),
  ).toBeVisible();
  await button.click();
  await expect(page).toHaveURL(new RegExp(MOCK_THREAD_ID_2 + "$"));
  expect(requests).toHaveLength(2);
  expect(requests[0]).toEqual({
    request_id: expect.stringMatching(/^[a-f0-9-]{36}$/),
    answerer: { kind: "assistant" },
  });
  expect(requests[1]).toEqual(requests[0]);
  await expect(page.getByText("report (2).pdf", { exact: true })).toBeVisible();
  await expect(page.getByText(/missing.pdf.*no longer shared/i)).toBeVisible();
  await expect(
    page.getByText(/Copied from.*Inventory handover.*Maya.*Sam/),
  ).toHaveCount(1);
  await page.getByRole("button", { name: "Retry copying files" }).click();
  await expect.poll(() => requests.length).toBe(3);
  expect(requests[2]).toEqual(requests[0]);
  const firstRun = page.waitForRequest(
    (r) =>
      r.method() === "POST" &&
      new URL(r.url()).pathname.endsWith("/runs/stream"),
  );
  const composer = page.getByPlaceholder("Type your message");
  await composer.fill("Please check the saved report.");
  await composer.press("Enter");
  const body = (await firstRun).postDataJSON();
  const sent = body.input.messages.at(-1);
  expect(sent.additional_kwargs.files).toEqual([
    expect.objectContaining({
      filename: "report (2).pdf",
      path: "/mnt/user-data/uploads/report (2).pdf",
      size: 17,
    }),
  ]);
});

test("a different chat owner and a read-only member cannot request publication or Continue", async ({
  page,
}) => {
  await setup(page);
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "reader",
        email: "reader@example.com",
        system_role: "user",
        needs_setup: false,
        permissions: ["threads:read", "runs:read"],
      },
    }),
  );
  await page.route("**/api/shared-conversations/" + publication, (route) =>
    route.fulfill({ json: { ...snapshot, can_remove: false } }),
  );
  const writes: string[] = [];
  page.on("request", (request) => {
    if (
      request.url().includes("/api/shared-conversations") &&
      request.method() !== "GET"
    )
      writes.push(request.url());
  });
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await expect(page.getByText("Hello", { exact: true }).last()).toBeVisible();
  await refreshAccount(page);
  await expect(
    page.getByRole("button", { name: "Share conversation with everyone" }),
  ).toHaveCount(0);
  await page.goto("/workspace/files/conversations/" + publication);
  await expect(
    page.getByRole("heading", { name: summary.title }),
  ).toBeVisible();
  await refreshAccount(page);
  await expect(
    page.getByRole("button", { name: /Continue with|Remove/ }),
  ).toHaveCount(0);
  expect(writes).toEqual([]);
});

test("removing a shared conversation preserves and names the retained files on the list", async ({
  page,
}) => {
  await setup(page);
  let removed = false;
  await page.route("**/api/v1/auth/users?**", (route) =>
    route.fulfill({
      json: {
        users: [
          {
            id: "publisher-jess",
            email: "jess@example.test",
            name: "Jess",
            active: true,
          },
        ],
      },
    }),
  );
  await page.route("**/api/shared-conversations/" + publication, (route) => {
    if (route.request().method() === "DELETE") {
      removed = true;
      return route.fulfill({
        json: {
          removed_publication_ids: [publication],
          retained: [{ path: "sibling.txt", publisher_id: "publisher-jess" }],
        },
      });
    }
    return route.fulfill({ json: snapshot });
  });
  await page.route("**/api/shared-conversations", (route) =>
    route.fulfill({
      json: {
        conversations: removed ? [] : [summary],
        truncated: false,
        next_before: null,
      },
    }),
  );
  await page.goto("/workspace/files/conversations/" + publication);
  await page
    .getByRole("button", { name: "More for this shared conversation" })
    .click();
  await page
    .getByRole("button", { name: "Remove from Company shared…" })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Remove this conversation from Company shared?",
  });
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await expect(dialog).toContainText("keep their conversations");
  await dialog.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\/files\/conversations$/);
  await expect(page.getByText(/Removed from Company shared\./)).toHaveCount(0);
  const retained = page.getByRole("status").filter({ hasText: "Files kept" });
  await expect(retained).toContainText(/sibling\.txt.*Jess/);
  await expect(
    page.getByRole("tabpanel").getByRole("link", { name: summary.title }),
  ).toHaveCount(0);
  await expect(page.getByText("No conversation is shared yet.")).toBeVisible();
});

test("a thread owner without history-read permission cannot preview or publish a snapshot", async ({
  page,
}) => {
  await setup(page);
  await page.route("**/api/v1/auth/me", (r) =>
    r.fulfill({
      json: {
        id: "default",
        email: "default@test.local",
        system_role: "user",
        permissions: ["threads:read", "threads:write"],
      },
    }),
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await expect(page.getByText("Hello", { exact: true }).last()).toBeVisible();
  await refreshAccount(page);
  await expect(
    page.getByRole("button", { name: "Share conversation with everyone" }),
  ).toHaveCount(0);
});

async function synthSource(page: Page, overrides: Partial<SynthDetail>) {
  const agent = workInstance(overrides);
  mockLangGraphAPI(page, {
    features: { agentInstancesEnabled: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: summary.title,
        messages: [{ id: "h", type: "human", content: "Source words" }],
        agent_instance: {
          id: agent.id,
          name: agent.name,
          status: agent.status,
          requester_id: "default",
        },
      },
    ],
  });
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: { enabled: true, execution: "ready" },
        shared_conversations: {
          version: 1,
          operations: ["read", "continue", "publish", "agent_publish"],
        },
      },
    }),
  );
  await page.route(
    (url) => url.pathname === "/api/agent-instances/" + agent.id,
    (route) => route.fulfill({ json: agent }),
  );
}
for (const [who, overrides] of [
  ["a person it is shared with", { access: "shared", owner_id: "colleague" }],
  ["its owner", {}],
  ["the owner of a private synth", { sharing: "private" }],
] as const) {
  test(`a conversation with a synth is shared with everyone by nobody: ${who}`, async ({
    page,
  }) => {
    await synthSource(page, overrides);
    const requests: string[] = [];
    page.on("request", (r) => {
      if (
        r.url().includes("/api/shared-conversations/draft") ||
        (r.method() === "POST" && r.url().endsWith("/api/shared-conversations"))
      )
        requests.push(r.url());
    });
    await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
    await expect(
      page.getByText("Source words", { exact: true }).last(),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Share conversation with everyone" }),
    ).toHaveCount(0);
    expect(requests).toEqual([]);
  });
}

test("a changed answerer requires another click and a new request for the offered assistant", async ({
  page,
}) => {
  await setup(page);
  const agent = { kind: "agent", id: "employee", name: "Maya" };
  const fallback = { kind: "assistant", reason: "paused" };
  const writes: { request_id: string; answerer: unknown }[] = [];
  await page.route("**/api/shared-conversations/" + publication, (r) =>
    r.fulfill({
      json: { ...snapshot, answerer: writes.length ? fallback : agent },
    }),
  );
  await page.route(
    "**/api/shared-conversations/" + publication + "/continue",
    (r) => {
      writes.push(r.request().postDataJSON());
      return writes.length === 1
        ? r.fulfill({
            status: 409,
            json: { detail: { code: "answerer_changed", answerer: fallback } },
          })
        : r.fulfill({
            json: {
              thread_id: MOCK_THREAD_ID_2,
              answerer: fallback,
              files: [],
            },
          });
    },
  );
  await page.goto("/workspace/files/conversations/" + publication);
  await expect(
    page.getByText(/available files \(1\).*new conversation with Maya/),
  ).toBeVisible();
  await page.getByRole("button", { name: "Continue with Maya" }).click();
  await expect(page.getByText(/Who can answer has changed/)).toBeVisible();
  await expect(page.getByText(/Maya is paused/)).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Continue with Maya" }),
  ).toHaveCount(0);
  expect(writes).toHaveLength(1);
  await page.getByRole("button", { name: "Continue with HartMesh" }).click();
  await expect(page).toHaveURL(new RegExp(MOCK_THREAD_ID_2 + "$"));
  expect(writes[0]?.answerer).toEqual({ kind: "agent", id: "employee" });
  expect(writes[1]?.answerer).toEqual({ kind: "assistant" });
  expect(writes[1]?.request_id).not.toBe(writes[0]?.request_id);
});

test("same-agent Continue replays one request and sends the returned Home filename in its first message", async ({
  page,
}) => {
  await setup(page);
  const agent = workInstance(),
    answerer = { kind: "agent", id: agent.id, name: agent.name };
  const binding = {
    id: agent.id,
    name: agent.name,
    status: agent.status,
    requester_id: "default",
  };
  await page.route("**/api/features", (r) =>
    r.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: { enabled: true, execution: "ready" },
        shared_conversations: {
          version: 1,
          operations: ["read", "publish", "continue"],
        },
      },
    }),
  );
  await page.route(
    (url) => url.pathname === "/api/agent-instances/" + agent.id,
    (r) => r.fulfill({ json: agent }),
  );
  await page.route("**/api/langgraph/threads/" + MOCK_THREAD_ID_2, (r) =>
    r.fulfill({
      json: {
        thread_id: MOCK_THREAD_ID_2,
        agent_instance: binding,
        owner_user_id: "default",
        metadata: {},
        values: { title: summary.title },
        status: "idle",
        created_at: summary.published_at,
        updated_at: summary.published_at,
      },
    }),
  );
  await page.route(
    "**/api/threads/" + MOCK_THREAD_ID_2 + "/shared-history",
    (r) =>
      r.fulfill({
        json: { publication_id: publication, message_ids: ["copied", "end"] },
      }),
  );
  await page.route("**/api/shared-conversations/" + publication, (r) =>
    r.fulfill({
      json: {
        ...snapshot,
        with: { kind: "employee", id: agent.id, name: "Maya" },
        answerer,
      },
    }),
  );
  const calls: { request_id: string; answerer: unknown }[] = [];
  await page.route(
    "**/api/shared-conversations/" + publication + "/continue",
    (r) => {
      calls.push(r.request().postDataJSON());
      if (calls.length === 1)
        return r.fulfill({ status: 503, json: { detail: "busy" } });
      if (calls.length === 2)
        return r.fulfill({
          status: 409,
          json: { detail: { code: "continuation_interrupted" } },
        });
      return r.fulfill({
        json: {
          thread_id: MOCK_THREAD_ID_2,
          answerer,
          files: [
            {
              status: "copied",
              path: member.path,
              attachment: {
                source: {
                  kind: "shared_publication",
                  publication_id: member.publication_id,
                  sha256: member.sha256,
                },
                filename: "report (2).pdf",
                virtual_path: "/mnt/user-data/uploads/report (2).pdf",
                sha256: member.sha256,
                size: member.size,
              },
            },
            {
              path: "missing.pdf",
              status: "not_copied",
              reason: "no_longer_shared",
            },
          ],
        },
      });
    },
  );
  await page.goto("/workspace/files/conversations/" + publication);
  const button = page.getByRole("button", { name: "Continue with Researcher" });
  await button.click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "This operation could not be completed. Try again." }),
  ).toBeVisible();
  await button.click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: /may already have created the conversation/ }),
  ).toBeVisible();
  await button.click();
  await expect(page).toHaveURL(new RegExp(MOCK_THREAD_ID_2 + "$"));
  await expect(page.getByText("report (2).pdf", { exact: true })).toBeVisible();
  await expect(page.getByText(/Researcher answers from here/)).toBeVisible();
  await page.getByRole("button", { name: "Retry copying files" }).click();
  await expect.poll(() => calls.length).toBe(4);
  expect(calls[0]?.answerer).toEqual({ kind: "agent", id: agent.id });
  expect(calls[1]).toEqual(calls[0]);
  expect(calls[2]).toEqual(calls[0]);
  expect(calls[3]).toEqual(calls[0]);
  const operations =
    "/api/agent-instances/" +
    agent.id +
    "/conversations/" +
    MOCK_THREAD_ID_2 +
    "/files/operations";
  let uploads = 0;
  await page.route(
    (url) => url.pathname === operations,
    (r) => {
      uploads++;
      return r.fulfill({
        status: 201,
        json: {
          path: "uploads/note (2).txt",
          sandbox_path: "/mnt/user-data/uploads/note (2).txt",
          size: 4,
          sha256: "c".repeat(64),
        },
      });
    },
  );
  await page.getByLabel("Upload files").setInputFiles({
    name: "note.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("note"),
  });
  await expect.poll(() => uploads).toBe(1);
  const request = page.waitForRequest(
    (r) => r.method() === "POST" && r.url().endsWith("/runs/stream"),
  );
  const input = page.getByPlaceholder("Type your message");
  await input.fill("Read the copied report.");
  await input.press("Enter");
  const body = (await request).postDataJSON();
  expect(body.input.messages.at(-1).additional_kwargs.files).toEqual([
    expect.objectContaining({
      filename: "note (2).txt",
      path: "/mnt/user-data/uploads/note (2).txt",
      size: 4,
    }),
    expect.objectContaining({
      filename: "report (2).pdf",
      path: "/mnt/user-data/uploads/report (2).pdf",
      size: 17,
    }),
  ]);
  expect(uploads).toBe(1);
});

test("Chinese says who can open the copies and an interrupted Continue keeps its original request", async ({
  page,
  baseURL,
}) => {
  await page
    .context()
    .addCookies([{ name: "locale", value: "zh-CN", url: baseURL! }]);
  await setup(page);
  await page.route("**/api/shared-conversations/" + publication, (r) =>
    r.fulfill({
      json: {
        ...snapshot,
        answerer: { kind: "agent", id: "employee", name: "Maya" },
      },
    }),
  );
  const requests: unknown[] = [];
  await page.route(
    "**/api/shared-conversations/" + publication + "/continue",
    (r) => {
      requests.push(r.request().postDataJSON());
      return r.fulfill({
        status: 409,
        json: { detail: { code: "continuation_interrupted" } },
      });
    },
  );
  await page.goto("/workspace/files/conversations/" + publication);
  const button = page.getByRole("button", { name: "与Maya继续对话" });
  await expect(
    page.getByText(/只有该对话中的人可以在那里打开这些文件/),
  ).toBeVisible();
  await button.click();
  await expect(
    page.getByText(/之前的尝试可能已创建对话或复制了文件/),
  ).toBeVisible();
  await button.click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1]).toEqual(requests[0]);
});

test("a damaged snapshot opens current Shared folder files through the file browser", async ({
  page,
}) => {
  await setup(page);
  const folder = "Conversations/Handbook · 01234567";
  const detail = {
    code: "snapshot-folder-available",
    publication_id: publication,
    folder,
    entries: ["new-arrival.txt", "files/"],
    truncated: false,
  };
  await page.route("**/api/shared-conversations/" + publication, (route) =>
    route.fulfill({ status: 404, json: { detail } }),
  );
  await page.route("**/api/file-browser/v1/shared/folder?**", (route) => {
    const current = collected("new-arrival.txt", false);
    return route.fulfill({
      json: {
        files: [{ ...current, path: folder + "/" + current.name }],
        truncated: false,
      },
    });
  });
  await page.goto("/workspace/files/conversations/" + publication);
  const main = page.getByRole("main");
  await expect(
    main.getByRole("button", { name: /Continue|Remove/ }),
  ).toHaveCount(0);
  await expect(main.getByRole("link", { name: /Download/ })).toHaveCount(0);
  await expect(
    main.getByRole("listitem").filter({ hasText: "new-arrival.txt" }),
  ).toBeVisible();
  await main.getByRole("link", { name: "View current folder files" }).click();
  await expect(page).toHaveURL(
    (url) =>
      url.pathname === "/workspace/files" &&
      url.searchParams.get("folder") === folder,
  );
  await expect(
    page.getByText("new-arrival.txt", { exact: true }).first(),
  ).toBeVisible();
});

test("share dialog names the limit blocking the draft", async ({ page }) => {
  await setup(page);
  const pathLimit =
    "A file's name or folder is too long to share. Rename it in the conversation, then share again.";
  const conversationLimit =
    "This conversation is too long to share as one copy.";
  const cases = [
    [
      "snapshot-file-count",
      "A shared copy can hold up to 64 files. This conversation returned more.",
    ],
    ["snapshot-path-limit", pathLimit],
    ["snapshot-path-depth", pathLimit],
    ["snapshot-source-path-limit", pathLimit],
    ["snapshot-manifest-limit", conversationLimit],
    ["snapshot-transcript-limit", conversationLimit],
    ["snapshot-message-count", "A shared copy can hold up to 10,000 messages."],
    [
      "snapshot-file-limit",
      "One of the files is larger than 20 MB, the most a shared copy can hold for one file.",
    ],
    [
      "snapshot-total-limit",
      "The files are larger than 100 MB together, the most a shared copy can hold.",
    ],
  ] as const;
  let code: string = cases[0][0];
  await page.route("**/api/shared-conversations/draft?**", (route) =>
    route.fulfill({ status: 413, json: { detail: { code } } }),
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await openConversationMenu(page);
  await page
    .getByRole("button", { name: /Share conversation with everyone…/ })
    .click();
  const alert = page.getByRole("dialog").getByRole("alert");
  for (const [next, message] of cases) {
    if (code !== next) {
      code = next;
      const response = page.waitForResponse((reply) =>
        reply.url().includes("/api/shared-conversations/draft?"),
      );
      await alert.getByRole("button").click();
      expect(await (await response).json()).toEqual({ detail: { code } });
    }
    await expect(alert).toContainText(message);
  }
});

test("reader ignores a recovery folder for a different publication or a refused read", async ({
  page,
}) => {
  await setup(page);
  const main = page.getByRole("main");
  let status = 404;
  let id = "another-publication";
  await page.route("**/api/shared-conversations/" + publication, (route) =>
    route.fulfill({
      status,
      json: {
        detail: {
          code: "snapshot-folder-available",
          publication_id: id,
          folder: "Conversations/Handbook · 01234567",
        },
      },
    }),
  );
  await page.goto("/workspace/files/conversations/" + publication);
  const retry = main.getByRole("button", { name: "Try again" });
  await expect(retry).toBeVisible();
  await expect(
    main.getByRole("link", { name: "View current folder files" }),
  ).toHaveCount(0);
  status = 403;
  id = publication;
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/shared-conversations/" + publication) &&
      r.status() === 403,
  );
  await retry.click();
  await response;
  await expect(retry).toBeVisible();
  await expect(
    main.getByRole("link", { name: "View current folder files" }),
  ).toHaveCount(0);
});

test("empty conversation offers no outside-recipient export hint", async ({
  page,
}) => {
  await setup(page, true, true);
  await page.route("**/api/shared-conversations/draft?**", (route) =>
    route.fulfill({
      status: 409,
      json: { detail: { code: "conversation-empty" } },
    }),
  );
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await openConversationMenu(page);
  await page
    .getByRole("button", { name: /Share conversation with everyone…/ })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("alert")).toContainText("no messages");
  await expect(dialog.getByText(/outside the company/)).toHaveCount(0);
});

for (const { width, height } of [
  { width: 360, height: 640 },
  { width: 360, height: 500 },
  { width: 1280, height: 400 },
]) {
  test(
    `share confirmation stays usable at ${width} × ${height}`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width, height });
      await setup(page);
      await page.route("**/api/shared-conversations/draft?**", (route) =>
        route.fulfill({
          json: {
            title: "Team notes",
            snapshot: "a".repeat(64),
            message_count: 12,
            files: Array.from({ length: 20 }, (_, index) => ({
              ...member,
              path: `notes-${index}.pdf`,
            })),
            already_shared: false,
            publication_id: null,
          },
        }),
      );
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await openConversationMenu(page);
      const trigger = page.getByRole("button", {
        name: /Share conversation with everyone…/,
      });
      await trigger.focus();
      await page.keyboard.press("Enter");

      const dialog = page.getByRole("dialog", {
        name: "Share conversation with everyone",
      });
      const confirm = dialog.getByRole("button", {
        name: "Share",
        exact: true,
      });
      await expect(confirm).toBeEnabled();
      await expect(confirm).toBeInViewport({ ratio: 1 });
      await expect(confirm).toBeVisible();
      await expect
        .poll(() =>
          dialog.evaluate((element) => element.getBoundingClientRect().bottom),
        )
        .toBeLessThanOrEqual(height);
      const list = dialog.getByText("notes-19.pdf", { exact: false });
      await list.scrollIntoViewIfNeeded();
      await expect(confirm).toBeInViewport({ ratio: 1 });

      await page.keyboard.press("Escape");
      await expect(page.getByTestId("conversation-more")).toBeFocused();
      if (
        width === 360 &&
        (await page.evaluate(() => navigator.maxTouchPoints > 0))
      ) {
        await openConversationMenu(page);
        await trigger.tap();
        await dialog.getByRole("button", { name: "Close", exact: true }).tap();
        await expect(page.getByTestId("conversation-more")).toBeFocused();
      }
    },
  );
}

test(
  "opens the complete shared conversation list and returns focus to the first row",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await setup(page);
    const title =
      "Follow-up on the winter inspection schedule for the west warehouse";
    const summaries = [
      { ...summary, title },
      {
        ...summary,
        publication_id: "2".repeat(32),
        title: "Garden supply inventory",
      },
      {
        ...summary,
        publication_id: "3".repeat(32),
        title: "Water meter readings",
      },
    ];
    await page.route("**/api/shared-conversations", (route) =>
      route.fulfill({
        json: { conversations: summaries, truncated: false, next_before: null },
      }),
    );
    await page.route("**/api/shared", (route) =>
      route.fulfill({ json: { files: [], count: 0, truncated: false } }),
    );
    await page.route("**/api/file-browser/v1/shared/folder?**", (route) =>
      route.fulfill({ json: { files: [], truncated: false } }),
    );
    await page.setViewportSize({ width: 320, height: 568 });
    await page.goto("/workspace/files?tab=shared");
    const shortcut = page.getByRole("link", {
      name: /Shared conversations.*3 conversations/,
    });
    await expect(shortcut).toBeVisible();
    await expect(
      page.getByText("No file is shared yet.", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("tabpanel").getByRole("link").first(),
    ).toHaveAttribute("href", "/workspace/files/conversations");
    await pressControl(page, shortcut);
    await expect(page).toHaveURL(/\/workspace\/files\/conversations$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      "Shared conversations",
    );
    await expect(page.getByRole("heading", { level: 1 })).toHaveCSS(
      "outline-style",
      "none",
    );
    await page.reload();
    const row = page.getByRole("link", { name: new RegExp(title) });
    await expect(row).toBeVisible();
    await expect(row.getByText(title, { exact: true })).toHaveCSS(
      "white-space",
      "normal",
    );
    expect(
      await row.evaluate(
        (element) => element.scrollWidth <= element.clientWidth,
      ),
    ).toBe(true);
    await page.goBack();
    await expect(page).toHaveURL(/tab=shared$/);
    await expect(shortcut).toBeFocused();
  },
);

test(
  "omits the shared-conversations row from a company with no shared conversations",
  { tag: ["@phone", "@workspace-smoke"] },
  async ({ page }) => {
    await setup(page);
    await page.route("**/api/shared-conversations", (route) =>
      route.fulfill({
        json: { conversations: [], truncated: false, next_before: null },
      }),
    );
    await page.goto("/workspace/files?tab=shared");
    await expect(
      page.getByRole("link", { name: /Shared conversations/ }),
    ).toHaveCount(0);
    await expect(page.getByText("ordinary.md", { exact: true })).toBeVisible();
  },
);

test("shared reader navigation and returning from a file @phone", async ({
  page,
  isMobile,
}) => {
  await setup(page);
  const root = "/workspace/files/conversations";
  await page.goto(root + "/" + publication);
  const heading = page.getByRole("heading", { name: summary.title });
  await expect(heading).toBeFocused();
  await expect(page.getByRole("main")).toHaveCount(1);
  if (isMobile) {
    await pressControl(
      page,
      page.getByRole("button", { name: "Open the menu" }),
    );
    await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible();
    await page.keyboard.press("Escape");
  }
  const files = page.getByRole("heading", {
    name: "Files in this conversation",
  });
  await pressControl(page, page.getByRole("link", { name: "2 files" }));
  await expect(files).toBeFocused();
  const row = page.getByRole("link", { name: /report\.pdf/ });
  await expect(row).toBeInViewport();
  await row.evaluate((el) => el.focus({ preventScroll: true }));
  const top = await row.evaluate((el) => el.getBoundingClientRect().top);
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("link", { name: "Download", exact: true }),
  ).toHaveAttribute(
    "href",
    `/api/shared-conversations/${publication}/members/${member.publication_id}?download=true`,
  );
  await expect(
    page
      .locator("section")
      .filter({ has: page.locator("[data-workspace-file-heading]") })
      .getByRole("button", { name: /More/ }),
  ).toHaveCount(0);
  await page.goBack();
  await expect(row).toBeFocused();
  await expect
    .poll(() => row.evaluate((el) => el.getBoundingClientRect().top))
    .toBeCloseTo(top, 0);
  await pressControl(
    page,
    page.getByRole("link", { name: "Shared conversations", exact: true }),
  );
  await expect(page).toHaveURL(new RegExp(root + "$"));
});

for (const index of [0, 1]) {
  test(
    "continue from shared reader position " + index + " @phone",
    async ({ page }) => {
      await setup(page);
      const url = "**/api/shared-conversations/" + publication;
      await page.route(url, (r) =>
        r.fulfill({
          json: {
            ...snapshot,
            with: null,
            messages: [
              ...snapshot.messages,
              ...snapshot.messages,
              snapshot.messages[0],
            ],
          },
        }),
      );
      await page.route(url + "/continue", (r) =>
        r.fulfill({
          json: {
            thread_id: MOCK_THREAD_ID_2,
            answerer: { kind: "assistant" },
            files: [],
          },
        }),
      );
      await page.route(
        "**/api/threads/" + MOCK_THREAD_ID_2 + "/shared-history",
        (r) =>
          r.fulfill({
            json: {
              publication_id: publication,
              message_ids: ["copied", "end"],
            },
          }),
      );
      await page.goto("/workspace/files/conversations/" + publication);
      const buttons = page.getByRole("button", {
        name: "Continue with HartMesh",
        exact: true,
      });
      await expect(buttons).toHaveCount(2);
      await buttons
        .nth(index)
        .evaluate((el) => el.focus({ preventScroll: true }));
      await page.keyboard.press("Enter");
      await expect(page).toHaveURL(new RegExp(MOCK_THREAD_ID_2 + "$"));
      await expect(
        page.getByText(/Copied from .*Inventory handover/).first(),
      ).toBeVisible();
    },
  );
}

test("removing a copy returns to the next row and leaves a dated byline @phone", async ({
  page,
}) => {
  await setup(page);
  const root = "/workspace/files/conversations";
  let removed = false;
  const next = {
    ...summary,
    title: "Afternoon inventory",
    publication_id: "a".repeat(32),
  };
  const first = {
    ...summary,
    title: "Morning inventory",
    publication_id: "b".repeat(32),
  };
  await page.route("**/api/shared-conversations", (r) =>
    r.fulfill({
      json: {
        conversations: removed ? [first, next] : [first, summary, next],
        truncated: false,
        next_before: null,
      },
    }),
  );
  await page.route("**/api/v1/auth/users?**", (r) =>
    r.fulfill({
      json: {
        users: [
          {
            id: summary.publisher_id,
            email: "sam@example.test",
            name: "Sam",
            active: true,
          },
        ],
      },
    }),
  );
  await page.route("**/api/shared-conversations/" + publication, (r) => {
    if (r.request().method() === "DELETE") {
      removed = true;
      return r.fulfill({
        json: { removed_publication_ids: [publication], retained: [] },
      });
    }
    return removed
      ? r.fulfill({
          status: 410,
          json: {
            detail: {
              code: "snapshot_removed",
              published_at: summary.published_at,
              publisher_id: summary.publisher_id,
              publisher: summary.publisher,
            },
          },
        })
      : r.fulfill({ json: snapshot });
  });
  await page.goto(root);
  await pressControl(
    page,
    page.getByRole("main").getByRole("link", { name: /Inventory handover/ }),
  );
  await pressControl(
    page,
    page.getByRole("button", { name: "More for this shared conversation" }),
  );
  await pressControl(
    page,
    page.getByRole("button", { name: "Remove from Company shared…" }),
  );
  const sheet = page.getByRole("dialog", {
    name: "Remove this conversation from Company shared?",
  });
  await expect(sheet.getByRole("button", { name: "Cancel" })).toBeFocused();
  expect(removed).toBe(false);
  await pressControl(
    page,
    sheet.getByRole("button", { name: "Remove", exact: true }),
  );
  await expect(page).toHaveURL(new RegExp(root + "$"));
  await expect(
    page.getByText("Removed “Inventory handover” from Company shared.").first(),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: /Afternoon inventory/ }),
  ).toBeFocused();
  await page.goto(root + "/" + publication);
  await expect(
    page.getByRole("heading", {
      name: "This conversation is no longer shared.",
    }),
  ).toBeFocused();
  await expect(
    page.getByText(
      "Sam shared it on October 1, 2026. It has since been removed from Company shared.",
    ),
  ).toBeVisible();
});

test("show a shared folder only when it includes independent files @phone", async ({
  page,
}) => {
  await setup(page);
  const directory = {
    name: "Conversations",
    path: "Conversations",
    kind: "directory",
  };
  await page.route("**/api/file-browser/v1/shared/folder?**", (r) =>
    r.fulfill({ json: { files: [directory], truncated: false } }),
  );
  const files = [collected("Conversations/Stock/files/table.csv", true)];
  await page.route("**/api/shared", (r) =>
    r.fulfill({ json: { files, count: files.length, truncated: false } }),
  );
  await page.goto("/workspace/files?tab=shared");
  await expect(
    page.getByRole("link", { name: /^Shared conversations/ }),
  ).toBeVisible();
  const empty = page.getByText("No file is shared yet.");
  await expect(empty).toBeVisible();
  const folder = page.locator('[data-file-control="Conversations"]');
  await expect(folder).toHaveCount(0);
  files.push(collected("Conversations/plan.txt", false));
  await page.reload();
  await expect(folder).toBeVisible();
  await expect(empty).toHaveCount(0);
});

test("a long conversation keeps a failed continuation and duplicate names clear @phone", async ({
  page,
}) => {
  await setup(page);
  const path = "**/api/shared-conversations/" + publication;
  const files = ["East", "West"].map((part, index) => ({
    ...member,
    path: "files/" + part + "/report.pdf",
    publication_id: String(2 + index).repeat(32),
    shared_path: "Conversations/April/files/" + part + "/report.pdf",
  }));
  await page.route(path, (r) =>
    r.fulfill({
      json: {
        ...snapshot,
        with: null,
        files,
        messages: Array.from({ length: 12 }, (_, i) => ({
          type: i % 2 ? "ai" : "human",
          content:
            "Inventory numbers for this section of the warehouse. ".repeat(5),
        })),
      },
    }),
  );
  await page.route(path + "/continue", (r) =>
    r.fulfill({ status: 503, json: { detail: { code: "shared-busy" } } }),
  );
  await page.goto("/workspace/files/conversations/" + publication);
  const controls = page.getByRole("button", { name: "Continue with HartMesh" });
  await expect(controls).toHaveCount(2);
  await controls
    .last()
    .evaluate((el) => el.scrollIntoView({ block: "center" }));
  await pressControl(page, controls.last());
  const refusal = page.locator('article [role="alert"]');
  await expect(refusal).toHaveText(/Company shared is busy/);
  await expect(refusal).toBeInViewport({ ratio: 1 });
  await expect(controls.last()).toBeInViewport();
  for (const label of ["East/report.pdf", "West/report.pdf"])
    await expect(
      page.getByRole("link", { name: new RegExp(label) }),
    ).toBeVisible();
});

for (const interrupted of [false, true])
  test(`Back restores the loaded shared pages, scroll and focused row (retry ${interrupted}) @phone`, async ({
    page,
  }) => {
    await setup(page);
    const rows = Array.from({ length: 240 }, (_, index) => ({
      ...summary,
      title: "Restock " + index,
      publication_id: index.toString(16).padStart(32, "0"),
    }));
    let offline = false;
    const current = rows[149]!;
    await page.route(/\/api\/shared-conversations(\?.*)?$/, (r) => {
      const before = new URL(r.request().url()).searchParams.get("before");
      if (offline)
        return r.fulfill({ status: 503, json: { detail: "offline" } });
      const start = before
        ? rows.findIndex((row) => row.publication_id === before) + 1
        : 0;
      const conversations = rows.slice(start, start + 100);
      const truncated = start + 100 < rows.length;
      return r.fulfill({
        json: {
          conversations,
          truncated,
          next_before: truncated ? conversations.at(-1)!.publication_id : null,
        },
      });
    });
    await page.route(
      "**/api/shared-conversations/" + current.publication_id,
      (r) => r.fulfill({ json: { ...snapshot, ...current } }),
    );
    await page.goto("/workspace/files/conversations");
    await page
      .getByRole("button", { name: "Load more conversations" })
      .evaluate((el) => el.scrollIntoView({ block: "center" }));
    await pressControl(
      page,
      page.getByRole("button", { name: "Load more conversations" }),
    );
    const links = page.locator("a[data-snapshot]");
    await expect(links).toHaveCount(200);
    const row = links.nth(149);
    await row.evaluate((el) => {
      el.scrollIntoView({ block: "center" });
      el.focus({ preventScroll: true });
    });
    const offset = () =>
      row.evaluate((el) => el.closest('[role="tabpanel"]')!.scrollTop);
    const before = await offset();
    expect(before).toBeGreaterThan(0);
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("heading", { level: 1, name: current.title }),
    ).toBeVisible();
    offline = interrupted;
    await page.goBack();
    if (interrupted) {
      const retry = page.getByRole("button", { name: "Try again" });
      await expect(retry).toBeVisible();
      offline = false;
      await pressControl(page, retry);
    }
    await expect(links).toHaveCount(200);
    await expect(row).toBeFocused();
    await expect.poll(offset).toBe(before);
  });

for (const replace of [false, true, "partial"] as const)
  test(`stopping clears the sharing confirmation and its undo action (replacement ${replace}) @phone`, async ({
    page,
  }) => {
    await setup(page);
    let live = false;
    const newer = "4".repeat(32);
    const intermediate = "5".repeat(32);
    let id = publication;
    await page.route("**/api/shared-conversations/mine?thread_id=*", (r) =>
      r.fulfill({
        json: {
          conversations: live
            ? [
                {
                  thread_id: MOCK_THREAD_ID,
                  publication_id: id,
                  published_at: summary.published_at,
                  current: !replace || id === newer,
                  can_remove: true,
                },
              ]
            : [],
        },
      }),
    );
    await page.route("**/api/shared-conversations/draft?**", (r) =>
      r.fulfill({
        json: {
          title: summary.title,
          snapshot: "b".repeat(64),
          message_count: 2,
          files: [{ ...member, path: "files/stock.md", size: 1000 }],
          already_shared: live && !replace,
          replaces:
            live && replace
              ? {
                  publication_id: id,
                  published_at: summary.published_at,
                }
              : undefined,
          publication_id: live && !replace ? id : null,
        },
      }),
    );
    await page.route("**/api/shared-conversations", (r) => {
      if (live)
        id = replace === "partial" && id === publication ? intermediate : newer;
      live = true;
      return r.fulfill({
        status: 201,
        json: {
          publication_id: id,
          already_shared: false,
          created_publication_ids: [id],
          earlier_copy_kept: id === intermediate,
          replaced_publication_id: id === newer ? publication : undefined,
          undo_receipt: id === newer ? null : "e".repeat(64),
        },
      });
    });
    await page.route(
      "**/api/shared-conversations/" + (replace ? newer : publication),
      (r) => {
        live = false;
        return r.fulfill({
          json: { removed_publication_ids: [id], retained: [] },
        });
      },
    );
    await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
    await openConversationMenu(page);
    await pressControl(
      page,
      page.getByRole("button", { name: /Share conversation with everyone…/ }),
    );
    const dialog = page.getByRole("dialog", {
      name: "Share conversation with everyone",
    });
    await expect(dialog).toContainText("stock.md · 1 KB");
    await expect(dialog).not.toContainText("files/stock.md");
    await pressControl(
      page,
      dialog.getByRole("button", { name: "Share", exact: true }),
    );
    const undo = page.getByRole("button", { name: "Undo", exact: true });
    await expect(undo).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Open the copy" }),
    ).toBeVisible();
    const earlier = page.getByText(
      "Shared again. The earlier copy could not be removed and is still in Company shared.",
    );
    if (replace === "partial") {
      await openConversationMenu(page);
      await pressControl(
        page,
        page.getByRole("button", {
          name: /Share the conversation as it is now/,
        }),
      );
      await pressControl(
        page,
        dialog.getByRole("button", { name: "Share", exact: true }),
      );
      await expect(earlier).toBeVisible();
      await expect(
        page.getByRole("link", { name: "Open the copy" }),
      ).toHaveAttribute(
        "href",
        "/workspace/files/conversations/" + intermediate,
      );
    }
    if (replace) {
      await openConversationMenu(page);
      await pressControl(
        page,
        page.getByRole("button", {
          name: /Share the conversation as it is now/,
        }),
      );
      await pressControl(
        page,
        dialog.getByRole("button", { name: "Share", exact: true }),
      );
      await expect(
        page.getByRole("link", { name: "Open the copy" }),
      ).toHaveAttribute("href", "/workspace/files/conversations/" + newer);
      await expect(undo).toHaveCount(0);
      await expect(earlier).toHaveCount(0);
    }
    await openConversationMenu(page);
    await pressControl(
      page,
      page.getByRole("button", { name: /^Stop sharing this conversation/ }),
    );
    const confirm = page.getByRole("alertdialog");
    for (const button of await confirm.getByRole("button").all()) {
      await expect(button).toBeInViewport({ ratio: 1 });
      expect(await button.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(
        true,
      );
    }
    await pressControl(
      page,
      confirm.getByRole("button", {
        name: "Stop sharing this conversation",
        exact: true,
      }),
    );
    await expect(
      page
        .getByText("No longer shared. Nobody else can open the copy now.")
        .first(),
    ).toBeVisible();
    await expect(undo).toHaveCount(0);
    await expect(
      page.getByText(/Shared with everyone at the company, in Company shared/),
    ).toHaveCount(0);
  });
