import { expect, test, type Page } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";
import { key, PROVIDER, read, row } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";
import { answers, answerWho } from "./utils/who-can-see";

// Ids of synths are the server's.
const SYNTH_ID = "5a".repeat(16);
const words = (en: string) => ({ en, zh: `${en}中` });
const SYNTH = {
  key: "synth:sample",
  id: SYNTH_ID,
  name: "Sample Clerk",
  owner: "Casey Holm",
};
const COMPANY = {
  key: "company",
  services: ["Sample Mail"],
  people: 3,
  apps: [],
};

async function open(
  page: Page,
  {
    role = "admin" as "admin" | "user",
    name = "Alex Example",
    replied = false as boolean | "unread",
    synths = [SYNTH],
    company = COMPANY as typeof COMPANY | null,
    synthsOn = true,
    address = "/workspace/chats/new",
    apps = () => [] as object[],
    /** False: an older server, which has no words for "Who can see what". */
    worded = true,
  } = {},
) {
  mockLangGraphAPI(page, {
    features: {
      firstPage: true,
      whereTextGoes: worded,
      agentInstancesEnabled: synthsOn,
      branding: { provider: { display_name: "Sample IT" } },
    },
  });
  await page.route("**/api/channels/providers", (route) =>
    route.fulfill({ json: { enabled: true, providers: apps() } }),
  );
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "default",
        email: "alex@example.test",
        name,
        system_role: role,
      },
    }),
  );
  await page.route("**/api/v1/auth/preferences", (route) =>
    replied === "unread"
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({ json: { first_reply_completed: replied } }),
  );
  await page.route("**/api/first-page?**", (route) =>
    route.fulfill({
      json: {
        rows: [
          {
            key: "pack:letter",
            id: "letter",
            does: "write",
            title: words("Draft a letter"),
            message: words("Draft a letter to "),
          },
        ],
        synths,
        company,
      },
    }),
  );
  await page.route("**/api/first-page/seen", (route) =>
    route.fulfill({ status: 204 }),
  );
  await answerWho(page, () =>
    role === "admin" ? answers.who_administrator : answers.who_person,
  );
  await page.goto(address);
  // The account the server drew has no name: read it again once the page
  // listens, which its rows show. A busy machine takes its time for that.
  await expect(page.getByTestId("new-chat-starters")).toBeVisible({
    timeout: 15_000,
  });
  await refreshAccount(page);
}

const rows = (page: Page) => page.getByTestId("new-chat-starters");
const hello = (page: Page) =>
  page.getByRole("heading", { name: "Welcome, Alex." });
const link = (page: Page) =>
  page.getByRole("button", { name: "Who can see what I write?" });
const part = (page: Page, name: string) =>
  page.getByRole("dialog").getByRole("heading", { name, exact: true });

test(
  "greets a new person, with synths first and the company last",
  { tag: "@phone" },
  async ({ page }) => {
    await open(page);
    await expect(hello(page)).toBeVisible();
    await expect(
      page.getByText("HartMesh is your company's AI assistant."),
    ).toBeVisible();
    await expect(rows(page).getByRole("button")).toHaveText([
      /Sample ClerkCasey Holm shares it with you\. Ask it something\./,
      /Draft a letter/,
      "Set up HartMesh for your companySample Mail connected · 3 people",
    ]);
    await expect(link(page)).toBeVisible();
  },
);

test("does not greet who had an answer, or may have", async ({ page }) => {
  for (const replied of [true, "unread"] as const) {
    await open(page, { replied, synths: [], company: null });
    await expect(rows(page).getByRole("button")).toHaveCount(1);
    await expect(page.getByRole("heading", { name: "New chat" })).toBeVisible();
    await expect(hello(page)).toHaveCount(0);
    await expect(link(page)).toBeVisible();
  }
});

test("neither greets a new person nor asks for rows where a skill is made", async ({
  page,
}) => {
  await open(page);
  await expect(hello(page)).toBeVisible();
  const asked: string[] = [];
  page.on("request", (request) => {
    const { pathname } = new URL(request.url());
    if (pathname === "/api/first-page") asked.push(pathname);
  });
  await page.goto("/workspace/chats/new?mode=skill");
  // The page is alive once it has put its own words into the box.
  await expect(page.getByRole("textbox", { name: "Message" })).not.toHaveValue(
    "",
  );
  await page.waitForTimeout(1_000);
  await expect(
    page.getByRole("heading", { name: "New chat", exact: true }),
  ).toBeVisible();
  await expect(hello(page)).toHaveCount(0);
  await expect(rows(page)).toHaveCount(0);
  expect(asked).toEqual([]);
});

test("opens a conversation with a synth from its row", async ({ page }) => {
  await open(page);
  const asked: string[] = [];
  await page.route(
    `**/api/agent-instances/${SYNTH_ID}/conversations`,
    (route) => {
      asked.push(route.request().method());
      return route.fulfill({ json: { thread_id: "with-sample" } });
    },
  );
  await rows(page)
    .getByRole("button", { name: /Sample Clerk/ })
    .click();
  await expect(page).toHaveURL(/\/workspace\/chats\/with-sample$/);
  expect(asked).toEqual(["POST"]);
});

test("leads to the company's page from its row", async ({ page }) => {
  await open(page);
  await rows(page)
    .getByRole("button", { name: /Set up HartMesh/ })
    .click();
  await expect(page).toHaveURL(/\/workspace\/setup$/);
});

test(
  "tells an administrator who can see what, and returns",
  { tag: "@phone" },
  async ({ page }) => {
    await open(page);
    await link(page).focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/settings=who/);
    const dialog = page.getByRole("dialog");
    for (const name of [
      "Your chats",
      "Where it is kept",
      "Synths",
      "The AI models",
      "Others who get something",
    ])
      await expect(part(page, name)).toBeVisible();
    await expect(dialog).toContainText("you can't open other people's");
    await expect(dialog).toContainText(
      "Hostwell can read what is kept there, chats included.",
    );
    await expect(dialog).toContainText("nobody else sees it");
    // The title, not its row in the list, on every size.
    await expect(
      dialog.getByRole("heading", { name: "Who can see what" }),
    ).toBeFocused();
    await expect(part(page, "The AI models")).toHaveAttribute(
      "id",
      "who-models",
    );
    await page.goBack();
    await expect(dialog).toHaveCount(0);
    await expect(link(page)).toBeFocused();
  },
);

test("tells everybody else their own version", async ({ page }) => {
  await open(page, {
    role: "user",
    company: null,
    address: "/workspace/chats/new?settings=who",
  });
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("not even an administrator");
  await expect(dialog).toContainText("If you don't want that, ask an");
  await expect(dialog).not.toContainText("Hostwell");
});

test("tells everybody else their own version with an older server", async ({
  page,
}) => {
  await open(page, {
    role: "user",
    company: null,
    synthsOn: false,
    address: "/workspace/chats/new?settings=who",
    worded: false,
  });
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("not even an administrator");
  await expect(dialog).toContainText(
    "The IT company that runs it can read what is kept there, chats included. An administrator can't.",
  );
  await expect(dialog).not.toContainText("chose the models");
  await expect(part(page, "Synths")).toHaveCount(0);
});

test("with an older server says who chose the models only without a company's own", async ({
  page,
}) => {
  await open(page, { worded: false });
  const gateway = await mockAIModels(page, {
    read: read([row("one")]),
  });
  await link(page).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Sample IT chose the models.");
  gateway.read = read([row("own", { asked: [key("k", "relayco"), PROVIDER] })]);
  const answered = ["ai-models", "company-model-keys"].map((path) =>
    page.waitForResponse((response) => response.url().endsWith(`/api/${path}`)),
  );
  await page.reload();
  await Promise.all(answered);
  await expect(part(page, "The AI models")).toBeVisible();
  // The answers are in; give the sentence the time it would need.
  await page.waitForTimeout(500);
  await expect(dialog).not.toContainText("chose the models");
});

test("only the setup row is active without an AI model", async ({ page }) => {
  await open(page);
  await page.route("**/api/models", (route) =>
    route.fulfill({
      json: { models: [], token_usage: { enabled: false } },
    }),
  );
  await page.reload();
  await expect(rows(page).getByRole("button")).toHaveText([
    /Set up HartMesh for your company/,
  ]);
});

for (const [state, words] of [
  ["are still loading", "Loading models…"],
  ["can't be loaded", "Models could not be loaded. Retry to send your draft."],
] as const)
  test(`invites to nothing while the AI models ${state}`, async ({ page }) => {
    await open(page);
    const answered = page.waitForResponse("**/api/first-page?**");
    await page.route("**/api/models", (route) =>
      state === "are still loading"
        ? new Promise<void>(() => undefined)
        : route.fulfill({ status: 503, json: {} }),
    );
    await page.reload();
    await answered;
    await expect(page.getByText(words)).toBeVisible();
    // The greeting stands without them, and stays so.
    await expect(link(page)).toBeVisible();
    await expect(rows(page)).toHaveCount(0);
  });

test("has its rows once the AI models are there", async ({ page }) => {
  await open(page);
  let answer: () => void = () => undefined;
  const asked = new Promise<void>((resolve) => (answer = resolve));
  await page.route("**/api/models", async (route) => {
    await asked;
    await route.fallback();
  });
  const answered = page.waitForResponse("**/api/first-page?**");
  await page.reload();
  await answered;
  await expect(rows(page)).toHaveCount(0);
  answer();
  await expect(rows(page).getByRole("button")).toHaveCount(3);
});

test("breaks no word on a small phone with large text @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await open(page);
  const size = () =>
    hello(page).evaluate((heading) => getComputedStyle(heading).fontSize);
  expect(await size()).toBe("22px");
  await page.addStyleTag({ content: "html { font-size: 200% }" });
  expect(await size()).toBe("44px");
  await expect
    .poll(() =>
      rows(page).evaluate((list) => {
        const walk = document.createTreeWalker(list, NodeFilter.SHOW_TEXT);
        const found: string[] = [];
        for (let node = walk.nextNode(); node; node = walk.nextNode())
          for (const word of node.textContent!.matchAll(/[\p{L}']+/gu)) {
            const range = document.createRange();
            range.setStart(node, word.index);
            range.setEnd(node, word.index + word[0].length);
            const tops = [...range.getClientRects()].map((box) =>
              Math.round(box.top),
            );
            if (new Set(tops).size > 1) found.push(word[0]);
          }
        return found;
      }),
    )
    .toEqual([]);
});

for (const [reader, role, inside] of [
  // The button stands in the text, so it comes before what is around it.
  ["an administrator", "admin", ["Open AI models"]],
  ["everybody else", "user", []],
] as const)
  test(`Tab goes on from the title and round Settings for ${reader}`, async ({
    page,
  }) => {
    await open(page, { role, company: null });
    await link(page).click();
    const dialog = page.getByRole("dialog");
    const title = dialog.getByRole("heading", { name: "Who can see what" });
    await expect(title).toBeFocused();
    // Before the server has answered there is no text to go on to.
    const text = dialog
      .getByRole("region")
      .getByRole("region", { name: "Who can see what" });
    await expect(text).toContainText("Where it is kept");
    await expect(title).toBeFocused();
    await expect(text.getByRole("button")).toHaveText([...inside]);
    await page.keyboard.press("Tab");
    await expect(text).toBeFocused();
    for (const name of inside) {
      await page.keyboard.press("Tab");
      await expect(text.getByRole("button", { name })).toBeFocused();
    }
    await page.keyboard.press("Tab");
    await expect(dialog.getByRole("button", { name: "Close" })).toBeFocused();
  });

const GROUPS =
  "If you talk to the AI in a group of a chat app, everyone in that group reads what you write and the answers.";

test("with an older server mentions group chats only with an active chat app", async ({
  page,
}) => {
  let providers: object[] = [];
  const slack = {
    provider: "slack",
    display_name: "Slack",
    enabled: true,
    configured: true,
    running: true,
    auth_mode: "",
    connection_status: "not_connected",
    credential_fields: [],
  };
  for (const role of ["admin", "user"] as const)
    for (const [list, said] of [
      [[slack], true],
      [[{ ...slack, switched_on: false }], false],
      [[], false],
    ] as const) {
      providers = [...list];
      const read = page.waitForResponse("**/api/channels/providers");
      await open(page, {
        role,
        company: null,
        address: "/workspace/chats/new?settings=who",
        apps: () => providers,
        worded: false,
      });
      await read;
      const chats = page
        .getByRole("dialog")
        .locator("div", {
          has: page.getByRole("heading", { name: "Your chats" }),
        })
        .last();
      await expect(chats).toContainText("open a copy.");
      if (said) await expect(chats).toContainText(`open a copy. ${GROUPS}`);
      else await expect(chats).not.toContainText("group of a chat app");
    }
});

test("with an older server says of a task only who can open it", async ({
  page,
}) => {
  for (const role of ["admin", "user"] as const) {
    await open(page, {
      role,
      company: null,
      address: "/workspace/chats/new?settings=who",
      worded: false,
    });
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(
      "Only the person who gives it a task can open the task, unless they open it to everyone who can use the synth. Its owner sees whose tasks there are, not what they say.",
    );
    await expect(dialog).not.toContainText("sees the tasks it is given");
  }
});
