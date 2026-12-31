import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  AGENT_ID,
  COLLEAGUE,
  MOCK_THREAD_ID,
  NOW,
  agent,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const participantPath = `**/api/agent-instances/${AGENT_ID}/conversations/${MOCK_THREAD_ID}/participants`;
const peopleTitle = "People in this conversation";
const addTitle = "Add a person";
const confirmTitle = "Add to this conversation?";
const address = `${"alex".repeat(15)}@depots.test`;
const history = [
  { id: "question", type: "human", content: "Which stock items are low?" },
  { id: "reply", type: "ai", content: "The desk has two labels left." },
];

const dialogOf = (page: Page, name: string) =>
  page.getByRole("dialog", { name, exact: true });
const button = (root: Page | Locator, name: string | RegExp) =>
  root.getByRole("button", { name, exact: typeof name === "string" });

async function press(page: Page, control: Locator, touch: boolean) {
  await expect(control).toBeVisible();
  await expect
    .poll(() =>
      control.evaluate(async (element) => {
        const bounds = () => {
          const { x, y, width, height } = element.getBoundingClientRect();
          return [x, y, width, height];
        };
        const before = bounds();
        for (let frame = 0; frame < 15; frame += 1) {
          await new Promise(requestAnimationFrame);
          if (bounds().some((value, index) => value !== before[index]))
            return false;
        }
        const [x, y, w, h] = before as [number, number, number, number];
        return element.contains(
          document.elementFromPoint(x + w / 2, y + h / 2),
        );
      }),
    )
    .toBe(true);
  const box = (await control.boundingBox())!;
  const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  expect(
    await control.evaluate(
      (element, { x, y }) => element.contains(document.elementFromPoint(x, y)),
      point,
    ),
  ).toBe(true);
  if (touch) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
  return point;
}

async function openPeople(page: Page, touch: boolean, count = 1) {
  await press(
    page,
    button(page, `People in this conversation: ${count}`),
    touch,
  );
  const list = dialogOf(page, peopleTitle);
  await expect(list).toBeVisible();
  return list;
}

async function openAdd(page: Page, touch: boolean) {
  const people = await openPeople(page, touch);
  await press(page, button(people, addTitle), touch);
  const add = dialogOf(page, addTitle);
  await expect(add).toBeVisible();
  await expect(add.getByRole("heading")).toBeFocused();
  return add;
}

async function chooseColleague(page: Page, add: Locator, touch: boolean) {
  await press(page, button(add, /Alex Rivera|alex.*@depots\.test/), touch);
  const confirm = dialogOf(page, confirmTitle);
  await expect(confirm).toBeVisible();
  await expect(button(confirm, "Cancel")).toBeFocused();
  return confirm;
}

async function setupPeople(
  page: Page,
  options: {
    shared?: boolean;
    long?: boolean;
    empty?: boolean;
    access?: "owner" | "shared";
    ownerId?: string | null;
    status?: "active" | "suspended";
  } = {},
) {
  const state = await setupAgents(page, {
    instance: agent({
      name: options.long
        ? "Quarterly stock inventory and supply requests in the southern service districts"
        : "Stock checker",
      owner_id: options.ownerId === undefined ? "default" : options.ownerId,
      access: options.access ?? "owner",
      sharing: "shared",
      shared_count: options.shared ? 1 : 0,
      status: options.status ?? "active",
    }),
    messages: options.empty ? [] : history,
  });
  if (options.shared) state.people.push(COLLEAGUE.id);
  if (options.long) {
    await page.route("**/api/v1/auth/users**", (route) =>
      route.fulfill({
        json: {
          users: [{ ...COLLEAGUE, name: null, email: address }],
        },
      }),
    );
  }
  const adds: object[] = [];
  let result: "done" | "lost" | "no-access" | "already-participant" = "done";
  const refuse = (next: typeof result) => {
    result = next;
  };
  await page.route(participantPath, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    adds.push(route.request().postDataJSON() as object);
    if (result === "lost") return route.abort("failed");
    if (result !== "done")
      return route.fulfill({
        status: 409,
        json: { reason: result, detail: "diagnostic field" },
      });
    const receipt = {
      user_id: COLLEAGUE.id,
      added_by: "default",
      added_at: NOW,
    };
    state.participants.participants = [
      ...state.participants.participants,
      receipt,
    ];
    return route.fulfill({ status: 201, json: receipt });
  });
  return { state, adds, refuse };
}

test("people and confirmation keep long names and addresses inside the sheet @phone", async ({
  page,
  hasTouch,
}) => {
  const { refuse } = await setupPeople(page, { long: true, shared: true });
  for (const [width, height] of [
    [320, 568],
    [360, 640],
    [375, 667],
    [640, 400],
    [768, 800],
    [1280, 800],
  ] as const) {
    await page.setViewportSize({ width, height });
    await page.goto(chat);
    const add = await openAdd(page, hasTouch);
    await expect(add.getByText(address, { exact: true })).toBeVisible();
    const confirm = await chooseColleague(page, add, hasTouch);
    await expect(confirm.getByText(address, { exact: true })).toHaveCount(1);
    const submit = button(confirm, "Add to this conversation");
    for (const control of [
      button(confirm, "Back"),
      button(confirm, "Cancel"),
      submit,
      button(confirm, "Close"),
    ]) {
      const box = (await control.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(
        hasTouch || width < 768 ? 44 : 36,
      );
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      expect(box.y + box.height).toBeLessThanOrEqual(height);
    }
    expect(
      await confirm.evaluate(
        (element) => element.scrollWidth <= element.clientWidth,
      ),
    ).toBe(true);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    if (width < 768) {
      const dialog = (await confirm.boundingBox())!;
      expect(dialog.y + dialog.height).toBeCloseTo(height, 0);
    } else {
      expect((await confirm.boundingBox())!.width).toBeLessThan(width);
    }
    refuse("lost");
    await press(page, submit, hasTouch);
    await expect(confirm.getByRole("alert")).toContainText(
      "could not be added.",
    );
    await expect(button(confirm, "Try again")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(confirm).toHaveCount(0);
  }
});

test("an added colleague is in the list, the bar and the conversation @phone", async ({
  page,
  hasTouch,
}) => {
  const { adds, refuse } = await setupPeople(page, { shared: true });
  await page.goto(chat);
  const confirm = await chooseColleague(
    page,
    await openAdd(page, hasTouch),
    hasTouch,
  );
  await expect(confirm.getByText(COLLEAGUE.email, { exact: true })).toHaveCount(
    1,
  );
  await expect(
    confirm.getByText(/from its start, and all its files/),
  ).toContainText("Everyone in the conversation will see that you added them.");
  await expect(
    confirm.getByText(/nobody can remove another person/),
  ).toContainText("This cannot be undone:");
  refuse("lost");
  const pressPoint = await press(
    page,
    button(confirm, "Add to this conversation"),
    hasTouch,
  );
  await expect(confirm.getByRole("alert")).toHaveText(
    "Alex Rivera could not be added. Try again.",
  );
  const retry = button(confirm, "Try again");
  await expect(retry).toBeFocused();
  expect(
    await retry.evaluate(
      (element, { x, y }) => element.contains(document.elementFromPoint(x, y)),
      pressPoint,
    ),
  ).toBe(true);
  refuse("done");
  if (hasTouch) await page.touchscreen.tap(pressPoint.x, pressPoint.y);
  else await page.mouse.click(pressPoint.x, pressPoint.y);
  const people = dialogOf(page, peopleTitle);
  await expect(people.getByRole("status")).toHaveText(
    "Alex Rivera was added. They can read this whole conversation and write in it.",
  );
  await expect(people.getByRole("listitem").last()).toContainText(
    "Added by you,",
  );
  await expect(button(people, addTitle)).toBeFocused();
  expect(adds).toEqual([{ user_id: COLLEAGUE.id }, { user_id: COLLEAGUE.id }]);
  await page.keyboard.press("Escape");
  await expect(
    page
      .getByRole("region", { name: "Conversation" })
      .getByText(/added Alex Rivera/),
  ).toBeVisible();
  await expect(button(page, "People in this conversation: 2")).toBeFocused();
});

test("a refused add replaces the warning and refreshes the choices @phone", async ({
  page,
  hasTouch,
}) => {
  const { state, refuse } = await setupPeople(page, { shared: true });
  await page.goto(chat);
  const add = await openAdd(page, hasTouch);
  const confirm = await chooseColleague(page, add, hasTouch);
  refuse("no-access");
  state.people = [];
  await press(page, button(confirm, "Add to this conversation"), hasTouch);
  await expect(confirm.getByRole("alert")).toHaveText(
    "Alex Rivera cannot be added: Stock checker is not shared with them. Share Stock checker with them first.",
  );
  await expect(confirm.getByText(/This cannot be undone/)).toHaveCount(0);
  await expect(button(confirm, "Cancel")).toHaveCount(0);
  const back = button(confirm, "Back to the list");
  await expect(back).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(
    add.getByText("Nobody else can use Stock checker yet."),
  ).toBeVisible();
  await expect(add.getByRole("heading")).toBeFocused();
});

for (const scenario of [
  {
    access: "owner",
    shared: true,
    words: "You can add only people Stock checker is shared with.",
    action: "Share it with someone else",
  },
  {
    access: "shared",
    ownerId: COLLEAGUE.id,
    words: "Only Alex Rivera can share Stock checker with more people.",
  },
  {
    access: "shared",
    ownerId: null,
    words:
      "Nobody can share Stock checker with more people until an administrator assigns an owner.",
  },
  {
    access: "owner",
    words: "Nobody else can use Stock checker yet.",
    action: "Share this synth",
  },
] as const) {
  test(`the add view explains ${scenario.words} @phone`, async ({
    page,
    hasTouch,
  }) => {
    await setupPeople(page, scenario);
    await page.goto(chat);
    const add = await openAdd(page, hasTouch);
    await expect(add.getByText(scenario.words, { exact: true })).toBeVisible();
    for (const label of ["Share this synth", "Share it with someone else"]) {
      await expect(button(add, label)).toHaveCount(
        "action" in scenario && scenario.action === label ? 1 : 0,
      );
    }
  });
}

async function findColleague(page: Page, share: Locator, touch: boolean) {
  await share.getByRole("combobox", { name: "Add people" }).fill("Alex");
  await press(page, share.getByRole("option", { name: /Alex Rivera/ }), touch);
  await press(page, button(share, "Share with 1 person"), touch);
}

test("sharing from Add returns to the refreshed choices or closes the sheet @phone", async ({
  page,
  hasTouch,
}) => {
  await setupPeople(page);
  await page.goto(chat);
  const add = await openAdd(page, hasTouch);
  const shareButton = button(add, "Share this synth");
  await press(page, shareButton, hasTouch);
  const share = dialogOf(page, "Share Stock checker");
  await press(page, button(share, "Cancel"), hasTouch);
  await expect(shareButton).toBeFocused();
  await press(page, shareButton, hasTouch);
  await findColleague(page, share, hasTouch);
  const result = dialogOf(page, "Shared");
  const addHere = button(result, "Add one of them here");
  await expect(addHere).toBeFocused();
  await expect(button(result, "Done")).toBeVisible();
  await press(page, addHere, hasTouch);
  await expect(add.getByRole("heading")).toBeFocused();
  const confirm = await chooseColleague(page, add, hasTouch);
  await press(page, button(confirm, "Add to this conversation"), hasTouch);
  await expect(dialogOf(page, peopleTitle).getByRole("status")).toContainText(
    "Alex Rivera was added.",
  );
  expect(new URL(page.url()).pathname).toBe(chat);
});

test("Done after sharing from Add returns focus to the people control @phone", async ({
  page,
  hasTouch,
}) => {
  await setupPeople(page);
  await page.goto(chat);
  const add = await openAdd(page, hasTouch);
  await press(page, button(add, "Share this synth"), hasTouch);
  const share = dialogOf(page, "Share Stock checker");
  await findColleague(page, share, hasTouch);
  await press(page, button(dialogOf(page, "Shared"), "Done"), hasTouch);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(button(page, "People in this conversation: 1")).toBeFocused();
  expect(new URL(page.url()).pathname).toBe(chat);
});

test("the first conversation offers sharing before the first message and returns to Add @phone", async ({
  page,
  hasTouch,
}) => {
  await setupPeople(page, { empty: true });
  await page.goto(`${chat}?welcome=1`);
  const shareButton = button(page, "Share this synth");
  const share = dialogOf(page, "Share Stock checker");
  const message = page.getByRole("textbox", { name: "Message", exact: true });
  const prefilled = page
    .getByRole("status")
    .filter({ hasText: "A first message is ready" });
  await expect(shareButton).toBeInViewport();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(
    "Guide discussion",
  );
  await expect(
    page.getByRole("heading", {
      level: 2,
      name: "Stock checker is ready",
      exact: true,
    }),
  ).toBeVisible();
  await expect(message).toHaveValue(/Hello Stock checker/);
  await expect(prefilled).toBeVisible();
  expect((await prefilled.boundingBox())!.y).toBeLessThan(
    (await message.boundingBox())!.y,
  );
  await press(page, shareButton, hasTouch);
  await findColleague(page, share, hasTouch);
  const result = dialogOf(page, "Shared");
  await expect(button(result, "Add one of them here")).toHaveCount(0);
  await press(page, button(result, "Done"), hasTouch);
  const shared = page
    .getByRole("status")
    .filter({ hasText: "Shared with 1 person." });
  await expect(shared).toHaveText(
    /Shared with 1 person\. To bring one of them into this conversation, add them here\. They then see all of it\./,
  );
  await expect(button(shared, addTitle)).toBeFocused();
  await press(page, button(shared, addTitle), hasTouch);
  await expect(dialogOf(page, addTitle).getByRole("heading")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(button(shared, addTitle)).toBeFocused();
  await message.fill("Check the remaining items");
  await expect(prefilled).toHaveCount(0);
});

test("the keyboard can go back a view or close to the people control @phone", async ({
  page,
}) => {
  await setupPeople(page, { shared: true });
  await page.goto(chat);
  const opener = button(page, "People in this conversation: 1");
  await expect(opener).toBeVisible();
  await opener.evaluate((element) => element.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  const list = dialogOf(page, peopleTitle);
  const remove = button(list, "Remove from my list");
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  const leave = page.getByRole("alertdialog", {
    name: "Remove this conversation from your list?",
  });
  await expect(button(leave, "Cancel")).toBeFocused();
  await expect(list).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(remove).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(button(list, addTitle)).toBeFocused();
  await page.keyboard.press("Enter");
  const add = dialogOf(page, addTitle);
  await expect(add.getByRole("heading")).toBeFocused();
  const colleague = button(add, /Alex Rivera/);
  await expect(colleague).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(colleague).toBeFocused();
  await page.keyboard.press("Enter");
  const confirm = dialogOf(page, confirmTitle);
  await expect(button(confirm, "Cancel")).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(button(confirm, "Back")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(add.getByRole("heading")).toBeFocused();
  await button(add, "Back").evaluate((element) =>
    element.focus({ preventScroll: true }),
  );
  await page.keyboard.press("Enter");
  await expect(button(list, addTitle)).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(opener).toBeFocused();
});

test("the owner resumes the synth and gets focus in the message box @phone", async ({
  page,
  hasTouch,
}) => {
  const { state } = await setupPeople(page, { status: "suspended" });
  await page.goto(chat);
  const pause = page
    .getByRole("status")
    .filter({ hasText: "Stock checker is paused." });
  const message = page.getByRole("textbox", { name: "Message", exact: true });
  await expect(pause).toContainText(
    "Nobody can talk to it or start its tasks until you resume it.",
  );
  await expect(message).toBeDisabled();
  await expect(message).toHaveAccessibleDescription(/Stock checker is paused/);
  await press(page, button(pause, "Resume"), hasTouch);
  await expect(pause).toHaveCount(0);
  await expect(message).toBeEnabled();
  await expect(message).toBeFocused();
  expect(state.lifecycle).toHaveLength(1);
  expect(state.lifecycle[0]!.action).toBe("restore");
});

for (const outcome of ["pending", "lost", "refused"] as const) {
  test(`a ${outcome} resume stays above the disabled message box @phone`, async ({
    page,
    hasTouch,
  }) => {
    const { state } = await setupPeople(page, { status: "suspended" });
    const requests: { action: string; operation_id: string }[] = [];
    await page.route(
      `**/api/agent-instances/${AGENT_ID}/lifecycle`,
      async (route) => {
        if (route.request().method() !== "POST") return route.fallback();
        const body = route
          .request()
          .postDataJSON() as (typeof requests)[number];
        requests.push(body);
        if (outcome === "lost" && requests.length === 1)
          return route.abort("failed");
        if (outcome === "refused")
          return route.fulfill({
            status: 409,
            json: { reason: "not-owner", detail: "diagnostic field" },
          });
        if (outcome === "pending")
          return route.fulfill({
            status: 202,
            json: {
              instance: state.instance,
              complete: false,
              operation_id: body.operation_id,
            },
          });
        return route.fallback();
      },
    );
    await page.goto(chat);
    const pause = page
      .getByRole("status")
      .filter({ hasText: "Stock checker is paused." });
    await press(page, button(pause, "Resume"), hasTouch);
    const message = page.getByRole("textbox", { name: "Message", exact: true });
    await expect(message).toBeDisabled();
    if (outcome === "pending") {
      await expect(message).toHaveAccessibleDescription(
        "We cannot confirm that Stock checker has stopped. Stock checker cannot work until this change is complete.",
      );
      await expect(button(page, "Resume")).toHaveCount(0);
    } else if (outcome === "refused") {
      await expect(
        page.getByRole("alert").filter({ hasText: /cannot|Only/ }),
      ).toBeVisible();
      await expect(page.getByText("diagnostic field")).toHaveCount(0);
    } else {
      await expect(message).toHaveAccessibleDescription(
        /It is not confirmed that the change was saved/,
      );
      const retry = page
        .getByRole("alert")
        .filter({ hasText: "It is not confirmed" });
      await press(page, button(retry, "Try again"), hasTouch);
      await expect(message).toBeEnabled();
      await expect(message).toBeFocused();
      expect(requests).toHaveLength(2);
      expect(requests[1]).toEqual(requests[0]);
    }
  });
}

test("removing the open chat from the list leads to a new one", async ({
  page,
}) => {
  await setupAgents(page);
  await page.goto("/workspace/files");
  await page.goto(chat);
  await page
    .locator("[data-sidebar='menu-action']")
    .filter({ hasText: "More" })
    .click({ force: true });
  await page.getByRole("menuitem", { name: "Remove from my list" }).click();
  await button(page.getByRole("alertdialog"), "Remove from my list").click();
  await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.goBack();
  await expect(page).toHaveURL(/\/workspace\/files$/);
});
