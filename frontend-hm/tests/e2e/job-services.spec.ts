import { mkdirSync } from "node:fs";

import {
  expect,
  test,
  type Locator,
  type Page,
  type Route,
} from "@playwright/test";

import { synthURL } from "../../src/core/agent-instances/addresses";
import type { NeededService } from "../../src/core/agent-instances/needed-services";
import type { SynthNeed } from "../../src/core/agent-instances/synths";
import {
  agent,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import { choiceWords } from "../fixtures/service-choice";

import { atEverySize, settled, sideways } from "./utils/low-rows";
import { expectPressableTarget } from "./utils/pressable-target";
import { expectSkillListBelowHeader } from "./utils/skill-list";
import { expectUncoveredFocus } from "./utils/uncovered-focus";

/** The services a synth's job needs, on the card of its first conversation. */

const SYNTH = agent().id;
const PATH = `/workspace/chats/${MOCK_THREAD_ID}`;
const SETTINGS = synthURL(SYNTH, { tab: "settings" });
const NEED = {
  service: "sample-shop",
  with: {
    en: "It can put the seeds you run short of into your basket.",
    zh: "它可以把快用完的种子放进你的购物篮。",
  },
  without: {
    en: "Without it, you get the order as a list to copy.",
    zh: "没有它时，你会得到一份可复制的订单清单。",
  },
};
const words = {
  en: {
    locale: "en-US",
    connect: "Connect: Sample Shop",
    question: "Connect Sample Shop",
    next: "Continue to Sample Works",
    cancel: "Cancel",
    change: "Change what it may do: Sample Shop",
    window: "Sample Shop for Gardener",
    save: "Save",
  },
  zh: {
    locale: "zh-CN",
    connect: "连接：Sample Shop",
    question: "连接 Sample Shop",
    next: "前往 Sample Works",
    cancel: "取消",
    change: "更改它可以做什么：Sample Shop",
    window: "Gardener 使用的 Sample Shop",
    save: "保存",
  },
};
type Copy = (typeof words)["en"];

const shop = (changes: Partial<NeededService> = {}): NeededService => ({
  service_id: "sample-shop",
  name: "Sample Shop",
  vendor: "Sample Works",
  picture: null,
  glyph: "cart",
  state: "not-connected",
  reason: null,
  account_label: null,
  choice: null,
  choices: choiceWords,
  limited: false,
  limit_note: null,
  provider_app: true,
  ...changes,
});
const connected = { account_label: "toni@example.com" };

const LIST: SynthNeed = {
  file: { en: "A seed list", zh: "种子清单" },
  for: "message",
};
const FORM: SynthNeed = {
  file: { en: "The order form", zh: "订货单" },
  for: "library",
};

async function arrange(
  page: Page,
  baseURL: string,
  first: NeededService,
  {
    copy = words.en,
    /** Something else is missing, so that the card is there in every state. */
    more = false,
    sharing = "private" as "private" | "shared",
    returned = null as object | null,
    needs = undefined as SynthNeed[] | undefined,
    given = {} as Record<string, string>,
    /** The synth's tasks, where one can be given a time. */
    tasks = undefined as object[] | undefined,
  } = {},
) {
  await page
    .context()
    .addCookies([{ name: "locale", value: copy.locale, url: baseURL }]);
  const state = await setupAgents(page, {
    instance: agent({
      name: "Gardener",
      sharing,
      job: {
        needs: needs ?? (more ? [LIST, NEED] : [NEED]),
        first: null,
        conversation: MOCK_THREAD_ID,
        given,
        hidden: false,
      },
    }),
  });
  Object.assign(state.feature, { synth_start: true, synth_tasks: !!tasks });
  if (tasks)
    await page.route("**/api/agent-instances/*/tasks?limit=1", (route) =>
      route.fulfill({ json: { tasks, work: [], next_cursor: null } }),
    );
  const now = { row: first, refuse: false };
  const writes: string[] = [];
  await page.route("**/api/agent-instances/*/needed-services?**", (route) =>
    route.fulfill({ json: { services: [now.row] } }),
  );
  // The list of a person's connections tells the same of the service.
  await page.route("**/api/agent-instances/*/my-connections", (route) => {
    const { service_id, name, picture, glyph, account_label } = now.row;
    return route.fulfill({
      json: {
        connections: [
          {
            service_id,
            name,
            picture,
            glyph,
            account_label,
            state: "connected",
            granted: now.row.state === "in-use",
            limited: false,
          },
        ],
      },
    });
  });
  await page.route("**/api/agent-instances/*/my-connections/**", (route) => {
    const request = route.request();
    const choice = request.url().endsWith("/choice");
    writes.push(`${request.method()} ${request.postData() ?? ""}`.trim());
    if (choice) now.row = { ...now.row, ...(request.postDataJSON() as object) };
    else {
      const on = request.method() === "PUT";
      now.row = {
        ...now.row,
        state: on ? "in-use" : "not-in-use",
        choice: on ? "without" : null,
      };
    }
    return route.fulfill({ status: 204 });
  });
  await page.route("**/api/connections/sample-shop/sign-in", (route) => {
    writes.push(route.request().postData() ?? "");
    return now.refuse
      ? route.fulfill({
          status: 409,
          json: { detail: "private diagnostic", reason: "sign-in-stopped" },
        })
      : route.fulfill({
          json: { authorize_url: "https://sign-in.example.test/allow" },
        });
  });
  // Nobody leaves this machine: the service's page is a word of the test's own.
  await page.route("https://sign-in.example.test/**", (route) =>
    route.fulfill({ contentType: "text/html", body: "<h1>Allow it?</h1>" }),
  );
  const told = { once: false, again: () => (told.once = false) };
  await page.route(/\/api\/connections(?:\?.*)?$/, (route) => {
    const once = route.request().url().includes("returned=1") && !told.once;
    if (once) told.once = true;
    return route.fulfill({
      json: {
        services: [],
        catalogue: "ready",
        categories: [],
        reason: null,
        sign_in: true,
        administrator: true,
        return_address: null,
        returned: once ? returned : null,
      },
    });
  });
  const open = (more = "") => page.goto(PATH + more);
  return { now, writes, open, told, state };
}

/** A file on its way to what the synth keeps; ``done`` lets it arrive. */
async function giveFile(
  page: Page,
  {
    state,
    start,
  }: {
    state: Awaited<ReturnType<typeof setupAgents>>;
    start: () => Promise<unknown>;
  },
) {
  let done: () => void = () => undefined;
  state.uploadGate = new Promise<void>((resolve) => (done = resolve));
  const noted: string[] = [];
  await page.route("**/api/agent-instances/*/job/files/0", (route) => {
    const { name } = route.request().postDataJSON() as { name: string };
    noted.push(name);
    state.instance.job!.given["0"] = name;
    return route.fulfill({ status: 204 });
  });
  await start();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /^(Add a file|添加文件): / }).click();
  await (
    await chooser
  ).setFiles({
    name: "form.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Beans"),
  });
  await expect(card(page)).toContainText(/Uploading…|正在上传…/);
  return { done, noted };
}

const card = (page: Page) =>
  page.getByRole("region", {
    name: /this job needs|这项工作需要/,
  });
const wide = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
/** What a part holds that is wider than its place. */
const cutOff = (part: Locator) =>
  part.evaluate((element) =>
    [
      element,
      ...element.querySelectorAll("li, form, fieldset, label, p, h2, button"),
    ]
      .filter((one) => one.scrollWidth > one.clientWidth + 1)
      .map((one) => one.textContent),
  );
async function picture(
  page: Page,
  name: string,
  { again, shows }: { again?: Locator; shows?: Locator } = {},
) {
  if (!process.env.PICTURES) return;
  mkdirSync(process.env.PICTURES, { recursive: true });
  await page.evaluate(() =>
    document.documentElement.style.removeProperty("font-size"),
  );
  for (const [width, height] of [
    [1280, 800],
    [768, 1024],
    [360, 640],
  ] as const) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(700);
    // A window closes where the page changes between a phone and a wider screen.
    if (again && !(await page.getByRole("dialog").isVisible())) {
      await again.click();
      await page.waitForTimeout(700);
    }
    await shows?.evaluate((one) => one.scrollIntoView({ block: "center" }));
    await page.screenshot({
      path: `${process.env.PICTURES}/${name}-${width}.png`,
    });
  }
}

test("a person is asked first, and leaves for the service by keyboard @phone @workspace-smoke", async ({
  page,
  baseURL,
}) => {
  const { writes, open } = await arrange(page, baseURL!, shop());
  await open();
  const connect = page.getByRole("button", { name: words.en.connect });
  await connect.press("Enter");
  const window = page.getByRole("dialog", { name: words.en.question });
  // Read out from the top, with the choice one step further.
  await expect(window.getByRole("heading")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(window).toHaveCount(0);
  await expect(connect).toBeFocused();
  expect(writes).toEqual([]);

  await connect.press("Enter");
  await window.getByRole("radio", { name: "Look only" }).focus();
  await page.keyboard.press("ArrowDown");
  await expect(
    window.getByRole("radio", { name: "May also order" }),
  ).toBeChecked();
  await window.getByRole("button", { name: words.en.next }).press("Enter");
  await expect(page.getByRole("heading", { name: "Allow it?" })).toBeVisible();
  expect(writes.map((body) => JSON.parse(body) as object)).toEqual([
    {
      scope: "personal",
      return_to: PATH,
      choice: "with",
      synth: SYNTH,
    },
  ]);
});

test("a refused sign-in is said in the window, which stays @phone", async ({
  page,
  baseURL,
}) => {
  const { now, open } = await arrange(page, baseURL!, shop());
  now.refuse = true;
  await open();
  await page.getByRole("button", { name: words.en.connect }).click();
  const window = page.getByRole("dialog", { name: words.en.question });
  await window.getByRole("button", { name: words.en.next }).click();
  await expect(window.getByRole("alert")).toContainText(
    "Signing in to Sample Shop isn't available right now.",
  );
  await expect(window.getByRole("alert")).toBeInViewport();
});

test("the account is switched on, allowed more and switched off by keyboard @phone @workspace-smoke", async ({
  page,
  baseURL,
}) => {
  const { writes, open } = await arrange(
    page,
    baseURL!,
    shop({ state: "not-in-use", ...connected }),
  );
  await open();
  const control = page.getByRole("switch", {
    name: "Let Gardener use your Sample Shop",
  });
  await expect(control).not.toBeChecked();
  await control.press("Space");
  await expect(control).toBeChecked();
  await expect(control).toBeFocused();
  await expect(card(page)).toContainText(
    "Look only. It can put the seeds you run short of into your basket. It uses toni@example.com, and only when you send it a message.",
  );
  const link = page.getByRole("button", { name: words.en.change });
  await link.press("Enter");
  const window = page.getByRole("dialog", { name: words.en.window });
  await expect(window.getByRole("radio", { name: "Look only" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await window.getByRole("button", { name: words.en.save }).press("Enter");
  await expect(window).toHaveCount(0);
  await expect(link).toBeFocused();
  await expect(card(page)).toContainText("May also order.");
  await control.press("Space");
  await expect(control).not.toBeChecked();
  await expect(link).toHaveCount(0);
  expect(writes).toEqual(["PUT", 'PUT {"choice":"with"}', "DELETE"]);
});

test("with a long message in the box, all of the card can be seen and pressed @phone", async ({
  page,
  baseURL,
  isMobile,
}) => {
  test.skip(!isMobile, "The two smallest screens.");
  test.setTimeout(60_000);
  const { open } = await arrange(page, baseURL!, shop());
  await open();
  const box = page.getByRole("textbox", { name: "Message", exact: true });
  await box.fill("Look at the shelves once more. ".repeat(20));
  const send = page.getByRole("button", { name: "Send", exact: true });
  for (const [width, height] of [
    [320, 568],
    [360, 640],
  ] as const) {
    await page.setViewportSize({ width, height });
    await page.evaluate(() =>
      document.documentElement.style.setProperty(
        "font-size",
        "200%",
        "important",
      ),
    );
    const at = `${width} by ${height}`;
    await expect(send, at).toBeInViewport({ ratio: 1 });
    // Everything in it, not only what has the focus, comes clear of the box.
    for (const part of await card(page).locator("button, p, h2, h3").all()) {
      if (!(await part.isVisible())) continue;
      await expect(async () => {
        await part.evaluate((item) => item.scrollIntoView({ block: "end" }));
        const clear = await part.evaluate((item) => {
          const seen = item.getBoundingClientRect();
          const under = document
            .querySelector("[data-message-box]")!
            .closest("form")!
            .getBoundingClientRect();
          return Math.round(under.top - seen.bottom);
        });
        expect(clear, `${at}: ${await part.textContent()}`).toBeGreaterThan(-1);
      }).toPass({ timeout: 5000 });
    }
    const connect = card(page).getByRole("button", { name: /^Connect/ });
    await expect(async () => {
      await box.focus();
      await connect.focus();
      await connect.evaluate((item) =>
        item.scrollIntoView({ block: "nearest" }),
      );
      await expectPressableTarget(connect, 24);
    }).toPass({ timeout: 10_000 });
    await expectPressableTarget(send, 44);
  }
});

test("above the card, too, the header hides nothing of the skills to choose from @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(page, baseURL!, shop());
  await open();
  await expect(card(page)).toBeVisible();
  await expectSkillListBelowHeader(page);
});

test("a phone that is turned keeps the text and the file of the message @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(page, baseURL!, shop());
  await page.setViewportSize({ width: 390, height: 844 });
  await open();
  await expect(card(page)).toBeVisible();
  const box = page.getByRole("textbox", { name: "Message", exact: true });
  await expect(box).toBeEditable();
  await box.fill("Look at these shelves");
  await page
    .locator("input[type='file'][multiple]")
    .first()
    .setInputFiles({
      name: "shelf-one.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("1"),
    });
  const file = page.locator("form").getByText("shelf-one.txt").first();
  await expect(file).toBeVisible();
  for (const [width, height] of [
    [844, 390],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(500);
    await expect(box, `${width}`).toHaveValue("Look at these shelves");
    await expect(file, `${width}`).toBeVisible();
  }
});

test("an administrator sees what is switched on for all where they can go on @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(
    page,
    baseURL!,
    shop({ state: "switched-off" }),
    { sharing: "shared" },
  );
  for (const [width, height] of [
    [390, 844],
    [360, 640],
    [1280, 720],
  ] as const) {
    await page.setViewportSize({ width, height });
    await open();
    await page.getByRole("button", { name: words.en.connect }).click();
    const window = page.getByRole("dialog", { name: words.en.question });
    await settled(window);
    await expect(
      window.getByRole("button", { name: words.en.next, exact: true }),
    ).toBeInViewport({ ratio: 1 });
    await expect(
      window.getByText(/^As the administrator you also switch/),
      `${width} by ${height}`,
    ).toBeInViewport({ ratio: 1 });
  }
});

test("what came of the sign-in is told on the card, and not again @phone", async ({
  page,
  baseURL,
}) => {
  const { open, told } = await arrange(
    page,
    baseURL!,
    shop({ state: "in-use", choice: "without", ...connected }),
    {
      returned: {
        service_id: "sample-shop",
        scope: "personal",
        outcome: "connected",
        detail: null,
        synth: { id: SYNTH, name: "Gardener" },
        switched_on: true,
      },
    },
  );
  await open("?connection_return=1");
  // Nothing is missing, and it is there all the same to say so.
  await expect(
    page.getByRole("region", { name: "It has what this job needs" }),
  ).toBeVisible();
  const line = card(page).getByRole("status");
  await expect(line).toContainText(
    "Sample Shop is connected as toni@example.com. Gardener can use it from your next message on.",
  );
  // The line stands below the row, and is in view without a hand on a phone.
  await page.setViewportSize({ width: 360, height: 720 });
  await page.goto(PATH);
  told.again();
  await open("?connection_return=1");
  await expect(line).toContainText("Sample Shop is connected");
  await expect(line).toBeInViewport({ ratio: 0.95 });
  await expectPressableTarget(line, 24);
  // Laid out anew on a wider screen, the card still tells of it.
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(line).toContainText("Sample Shop is connected");
  const change = card(page).getByRole("button", {
    name: "Change what it may do",
  });
  await change.focus();
  await page.setViewportSize({ width: 360, height: 720 });
  await expect(change).toBeFocused();
  await picture(page, "returned");
  await expect(page).not.toHaveURL(/connection_return/);
  await page.reload();
  await expect(page.locator("textarea[name='message']")).toBeVisible();
  await expect(card(page)).toHaveCount(0);
});

test("nobody leaves for a service before the file they gave is there @phone", async ({
  page,
  baseURL,
}) => {
  const { state, open } = await arrange(page, baseURL!, shop(), {
    needs: [FORM, NEED],
  });
  const { done, noted } = await giveFile(page, { state, start: open });
  const connect = page.getByRole("button", { name: words.en.connect });
  await connect.click();
  const window = page.getByRole("dialog", { name: words.en.question });
  const next = window.getByRole("button", { name: words.en.next, exact: true });
  await expect(window.getByText(/^form\.txt: Uploading…/)).toBeInViewport({
    ratio: 1,
  });
  await expect(next).toBeDisabled();
  await expect(window.getByRole("button", { name: "Cancel" })).toBeEnabled();
  await picture(page, "question-upload", { again: connect });
  // Read aloud once it is there, and not at each percent.
  const heard = window.getByRole("status");
  await expect(heard).toHaveText("");
  done();
  await expect(next).toBeEnabled();
  await expect(heard).toHaveText(
    "It has form.txt, in every conversation. You can continue now.",
  );
  await expect(window.getByText(/Uploading…/)).toHaveCount(0);
  expect(noted).toEqual(["form.txt"]);
  await next.click();
  await expect(page.getByText("Allow it?")).toBeVisible();
});

/**
 * Two message files chosen while the upload is held, and the person on the way
 * to a service. Each save of a note waits for the test's answer.
 */
async function leavingWithFiles(page: Page, baseURL: string) {
  const PRICES: SynthNeed = {
    file: { en: "A price list", zh: "价目表" },
    for: "message",
  };
  const { state, open } = await arrange(page, baseURL, shop(), {
    needs: [LIST, PRICES, NEED],
  });
  let upload: () => void = () => undefined;
  state.uploadGate = new Promise<void>((resolve) => (upload = resolve));
  const notes = new Map<string, Route>();
  await page.route("**/api/agent-instances/*/job/files/*", (route) => {
    notes.set((route.request().postDataJSON() as { name: string }).name, route);
  });
  await open();
  for (const [need, name] of [
    ["A seed list", "seeds.txt"],
    ["A price list", "prices.txt"],
  ] as const) {
    const chooser = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: `Add a file: ${need}` }).click();
    await (
      await chooser
    ).setFiles({ name, mimeType: "text/plain", buffer: Buffer.from("Beans") });
  }
  await page.getByRole("button", { name: words.en.connect }).click();
  const asked = page.waitForResponse("**/sign-in");
  await page
    .getByRole("dialog", { name: words.en.question })
    .getByRole("button", { name: words.en.next, exact: true })
    .click();
  await asked;
  upload();
  // Both are saved in the conversation, and both notes are under way: a page
  // that had not waited for the files would be gone before it noted them.
  await expect.poll(() => [...notes.keys()].sort()).toHaveLength(2);
  const answer = (name: string, status: number) =>
    notes
      .get(name)!
      .fulfill(status === 204 ? { status } : { status, json: {} });
  return { answer };
}

test("nobody leaves for a service before the files for the message are noted @phone", async ({
  page,
  baseURL,
}) => {
  const { answer } = await leavingWithFiles(page, baseURL!);
  await expect(page.getByText("Allow it?")).toHaveCount(0);
  await answer("prices.txt", 204);
  await answer("seeds.txt", 204);
  await expect(page.getByText("Allow it?")).toBeVisible();
});

for (const [lost, kept] of [
  ["seeds.txt", "prices.txt"],
  ["prices.txt", "seeds.txt"],
] as const)
  test(`the page stays when the note of ${lost} cannot be saved`, async ({
    page,
    baseURL,
  }) => {
    const { answer } = await leavingWithFiles(page, baseURL!);
    await answer(kept, 204);
    await answer(lost, 500);
    // Said in the question, which stays.
    await expect(
      page
        .getByRole("dialog", { name: words.en.question })
        .getByRole("alert")
        .filter({ hasText: "That could not be saved. Try again." }),
    ).toBeVisible();
    await expect(page.getByText("Allow it?")).toHaveCount(0);
  });

for (const [language, copy] of Object.entries(words) as ["en" | "zh", Copy][])
  test(`a file refused while the question is open is said there, ${language} @phone`, async ({
    page,
    baseURL,
  }) => {
    const { state, open } = await arrange(page, baseURL!, shop(), {
      copy,
      needs: [FORM, NEED],
    });
    const { done, noted } = await giveFile(page, { state, start: open });
    state.uploadRefusal = "file-too-large";
    const connect = page.getByRole("button", { name: copy.connect });
    await connect.click();
    const window = page.getByRole("dialog", { name: copy.question });
    const next = window.getByRole("button", { name: copy.next, exact: true });
    await expect(next).toBeDisabled();
    // Down at the choice, where the top of the question is out of sight.
    await window.getByRole("radio").last().scrollIntoViewIfNeeded();
    done();
    const refusal = window.getByRole("alert");
    await expect(refusal).toContainText(
      { en: "form.txt is larger than 64", zh: "form.txt 超过" }[language],
    );
    await expect(refusal).toBeInViewport({ ratio: 1 });
    await expect(window.getByRole("status")).toHaveText("");
    await picture(page, `question-refused-${language}`, { again: connect });
    // Whoever has read it may go on without the file.
    await expect(next).toBeEnabled();
    await next.click();
    await expect(page.getByText("Allow it?")).toBeVisible();
    expect(noted).toEqual([]);
  });

test("while the sign-in begins, a refused file is not sent again @phone", async ({
  page,
  baseURL,
}) => {
  const { state, open } = await arrange(page, baseURL!, shop(), {
    needs: [FORM, NEED],
  });
  const { done } = await giveFile(page, { state, start: open });
  state.uploadRefusal = "file-write-failed";
  await page.getByRole("button", { name: words.en.connect }).click();
  const window = page.getByRole("dialog", { name: words.en.question });
  done();
  const again = window.getByRole("button", { name: "Try again", exact: true });
  await expect(again).toBeEnabled();
  let begin: () => void = () => undefined;
  const begun = new Promise<void>((resolve) => (begin = resolve));
  await page.route("**/api/connections/sample-shop/sign-in", async (route) => {
    await begun;
    await route.fallback();
  });
  await window
    .getByRole("button", { name: words.en.next, exact: true })
    .click();
  await expect(again).toBeDisabled();
  begin();
  await expect(page.getByText("Allow it?")).toBeVisible();
});

for (const arrives of [true, false])
  test(`signing in again waits for the file, which ${arrives ? "arrives" : "is refused"} @phone`, async ({
    page,
    baseURL,
  }) => {
    const { state, open, writes } = await arrange(
      page,
      baseURL!,
      shop({ state: "needs-reconnect", ...connected }),
      { needs: [FORM, NEED] },
    );
    const { done, noted } = await giveFile(page, { state, start: open });
    if (!arrives) state.uploadRefusal = "files-full";
    await page.getByRole("button", { name: /^Reconnect/ }).click();
    await expect.poll(() => writes.length).toBe(1);
    // Long enough for a page that does not wait.
    await page.waitForTimeout(500);
    await expect(card(page)).toContainText("Uploading…");
    done();
    if (arrives) {
      await expect(page.getByText("Allow it?")).toBeVisible();
      expect(noted).toEqual(["form.txt"]);
      return;
    }
    await expect(card(page)).toContainText("form.txt");
    await expect(card(page)).not.toContainText("Uploading…");
    await expect(
      page.getByRole("button", { name: /^Reconnect/ }),
    ).toBeEnabled();
    expect(noted).toEqual([]);
  });

test("a file given in the settings arrives though another tab is opened @phone", async ({
  page,
  baseURL,
}) => {
  const { state } = await arrange(page, baseURL!, shop(), {
    needs: [FORM, NEED],
  });
  const { done, noted } = await giveFile(page, {
    state,
    start: () => page.goto(SETTINGS),
  });
  await page.getByRole("tab", { name: "Files", exact: true }).click();
  await expect(card(page)).toHaveCount(0);
  await page.getByRole("tab", { name: "Settings", exact: true }).click();
  await expect(card(page)).toContainText("Uploading…");
  await page.getByRole("tab", { name: "Files", exact: true }).click();
  await expect(card(page)).toHaveCount(0);
  done();
  await expect.poll(() => noted).toEqual(["form.txt"]);
  await page.getByRole("tab", { name: "Settings", exact: true }).click();
  await expect(card(page)).toContainText(
    "It has form.txt, in every conversation.",
  );
});

test("setting a time keeps the message and its file for the way back @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(page, baseURL!, shop(), {
    needs: [LIST, { time: "every evening" }],
    tasks: [],
  });
  await open();
  const box = page.locator("textarea[name='message']");
  await box.fill("Look at the beds by the wall first.");
  await page
    .locator("input[type='file'][multiple]")
    .first()
    .setInputFiles({
      name: "note.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Beans"),
    });
  const chip = page.locator("form").getByText("note.txt").first();
  await expect(chip).toBeVisible();
  await page.getByRole("link", { name: "Set a time: every evening" }).click();
  await expect(page).toHaveURL(/assignment=new&when=repeats/);
  await page.goBack();
  await expect(chip).toBeVisible();
  await expect(box).toHaveValue("Look at the beds by the wall first.");
});

test("back from the form for a task, the row for the time is in view @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(
    page,
    baseURL!,
    shop({ state: "in-use", choice: "without", ...connected }),
    { needs: [LIST, FORM, NEED, { time: "every evening" }], tasks: [] },
  );
  await page.setViewportSize({ width: 360, height: 640 });
  await open();
  const set = page.getByRole("link", { name: "Set a time: every evening" });
  await set.click();
  await expect(page).toHaveURL(/assignment=new&when=repeats/);
  await page.goBack();
  await expect(set).toBeInViewport({ ratio: 1 });
  // It stays there while the rest of the page comes in.
  await page.waitForTimeout(1000);
  await expect(set).toBeInViewport({ ratio: 1 });
});

test("a file kept for too short over the form is spoken of @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(page, baseURL!, shop(), {
    needs: [LIST, { time: "every evening" }],
    tasks: [],
  });
  await page.clock.install();
  await open();
  const box = page.locator("textarea[name='message']");
  await box.fill("Look at the beds by the wall first.");
  await page
    .locator("input[type='file'][multiple]")
    .first()
    .setInputFiles({
      name: "note.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Beans"),
    });
  await expect(
    page.locator("form").getByText("note.txt").first(),
  ).toBeVisible();
  await page.getByRole("link", { name: "Set a time: every evening" }).click();
  await expect(page).toHaveURL(/assignment=new&when=repeats/);
  await page.clock.fastForward("16:00");
  await page.goBack();
  const told = page.getByRole("alert").filter({ hasText: "no longer here" });
  await expect(told).toContainText(
    "Your attached files are no longer here. They were kept for 15 minutes. Attach them again.",
  );
  await expect(box).toHaveValue("Look at the beds by the wall first.");
  await told.getByRole("button", { name: "Dismiss" }).click();
  await expect(told).toHaveCount(0);
  await expect(box).toBeFocused();
});

test("attaching a file again takes the notice away @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(page, baseURL!, shop(), {
    needs: [LIST, { time: "every evening" }],
    tasks: [],
  });
  await page.clock.install();
  await open();
  const input = page.locator("input[type='file'][multiple]").first();
  const note = {
    name: "note.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Beans"),
  };
  const chip = page.locator("form").getByText("note.txt").first();
  await input.setInputFiles(note);
  await expect(chip).toBeVisible();
  await page.getByRole("link", { name: "Set a time: every evening" }).click();
  await expect(page).toHaveURL(/assignment=new&when=repeats/);
  await page.clock.fastForward("16:00");
  await page.goBack();
  const told = page.getByRole("alert").filter({ hasText: "no longer here" });
  await expect(told).toBeVisible();
  await input.setInputFiles(note);
  await expect(chip).toBeVisible();
  await expect(told).toHaveCount(0);
});

test("setting a time waits for a file on its way @phone", async ({
  page,
  baseURL,
}) => {
  const { state, open } = await arrange(page, baseURL!, shop(), {
    needs: [FORM, { time: "every evening" }],
    tasks: [],
  });
  const { done, noted } = await giveFile(page, { state, start: open });
  await page.getByRole("link", { name: "Set a time: every evening" }).click();
  // Long enough for a page that does not wait.
  await page.waitForTimeout(500);
  await expect(card(page)).toContainText("Uploading…");
  done();
  await expect(page).toHaveURL(/assignment=new&when=repeats/);
  expect(noted).toEqual(["form.txt"]);
});

test("tasks that can't be read bring no card, and nothing is said of them @phone", async ({
  page,
  baseURL,
}) => {
  const { state, open } = await arrange(page, baseURL!, shop(), {
    needs: [{ time: "every evening" }],
    tasks: [],
  });
  await page.route("**/api/agent-instances/*/tasks?limit=1", (route) =>
    route.fulfill({ status: 500, json: { detail: "private diagnostic" } }),
  );
  const read = page.waitForResponse(/tasks\?limit=1/);
  await open();
  await read;
  await page.waitForTimeout(500);
  await expect(card(page)).toHaveCount(0);
  state.instance.job!.needs = [LIST, { time: "every evening" }];
  await open();
  const row = card(page)
    .getByRole("listitem")
    .filter({ hasText: "A time to start by itself" });
  await expect(row).toContainText('You said "every evening".');
  await expect(row).not.toContainText("Until");
  await expect(row.getByRole("link")).toHaveCount(0);
});

test("setting up a service leads to the page of the services @phone", async ({
  page,
  baseURL,
}) => {
  const { open } = await arrange(page, baseURL!, shop({ state: "set-up" }));
  await open();
  await page.getByRole("button", { name: "Set up: Sample Shop" }).click();
  await expect(page).toHaveURL(/settings=connections/);
  await expect(page).toHaveURL(/connections_page=services/);
  await expect(page.getByRole("dialog").first()).toBeVisible();
});

const rows: [string, Partial<NeededService>][] = [
  ["in use", { state: "in-use", choice: "without", ...connected }],
  ["off here", { state: "not-in-use", ...connected }],
  [
    "to reconnect",
    { state: "needs-reconnect", reason: "client-replaced", ...connected },
  ],
  ["not connected", {}],
  ["to set up", { state: "set-up" }],
  ["to ask for", { state: "ask-administrator" }],
  [
    "unavailable",
    { state: "unavailable", reason: "app-unavailable", ...connected },
  ],
];
for (const [language, copy] of Object.entries(words) as [string, Copy][]) {
  test(`each row holds at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    baseURL,
    isMobile,
  }) => {
    test.setTimeout(150_000);
    const { now, open } = await arrange(page, baseURL!, shop(), {
      copy,
      more: true,
      sharing: "shared",
    });
    for (const [name, changes] of rows) {
      now.row = shop(changes);
      await open();
      await expect(card(page)).toBeVisible();
      await atEverySize(page, async (small) => {
        expect(await wide(page), name).toBeLessThanOrEqual(0);
        expect(await cutOff(card(page)), name).toEqual([]);
        // The bar beside the page may still be moving into its place.
        await expect
          .poll(() =>
            card(page).evaluate((part) => {
              const { left, right } = part.getBoundingClientRect();
              return left >= 0 && right <= innerWidth;
            }),
          )
          .toBe(true);
        for (const control of await card(page)
          .locator("button:not([data-slot=switch])")
          .all()) {
          const inText =
            (await control.getAttribute("data-variant")) === "link";
          await expect(async () => {
            await control.evaluate((button) =>
              button.scrollIntoView({ block: "center" }),
            );
            await expectPressableTarget(
              control,
              small && isMobile && !inText ? 44 : 24,
            );
          }).toPass({ timeout: 15_000 });
        }
      });
      await picture(page, `${name}-${language}`.replaceAll(" ", "-"), {
        shows: card(page).getByRole("listitem").last(),
      });
    }
  });

  test(`the question holds at every size, ${language} @phone @workspace-smoke`, async ({
    page,
    baseURL,
    isMobile,
  }) => {
    test.setTimeout(90_000);
    // Everything that can be said at once.
    const { open } = await arrange(
      page,
      baseURL!,
      shop({ state: "switched-off", limited: true }),
      { copy, sharing: "shared" },
    );
    await open();
    const connect = page.getByRole("button", { name: copy.connect });
    const window = page.getByRole("dialog", { name: copy.question });
    await expect(connect).toBeVisible();
    await atEverySize(page, async (small) => {
      // The conversation is laid out anew between a phone and a wider screen.
      await expect(async () => {
        if (!(await window.isVisible())) await connect.click({ timeout: 2000 });
        await settled(window);
        await expect(window).toBeVisible();
      }).toPass();
      expect(await wide(page)).toBeLessThanOrEqual(0);
      expect(await sideways(window)).toBeLessThanOrEqual(1);
      expect(await cutOff(window)).toEqual([]);
      for (const name of [copy.cancel, copy.next])
        await expectPressableTarget(
          window.getByRole("button", { name, exact: true }),
          small && isMobile ? 44 : 24,
        );
      // One line is only for being read aloud.
      for (const part of await window
        .locator("form p:not(.sr-only), form label")
        .all()) {
        await part.scrollIntoViewIfNeeded();
        await expect(part).toBeInViewport();
      }
      await expectUncoveredFocus(window);
    });
    await picture(page, `question-${language}`, { again: connect });
  });
}

for (const [language, copy] of Object.entries(words) as ["en" | "zh", Copy][]) {
  const said = {
    en: {
      title: "A time to start by itself",
      text: `You said "every evening". It can't start by itself yet: write to it when you want the work done.`,
      until: `You said "every evening". Until you give it a task that repeats, it works only when you write to it.`,
      notYourOwn: "Such a task doesn't use your own Sample Shop.",
      set: "Set a time: every evening",
      repeats: "Repeats",
      done: "It has a task that repeats.",
      hide: "Hide this",
      has: "It has what this job needs",
      needs: "Give it what this job needs",
    },
    zh: {
      title: "自动开始的时间",
      text: "你提到了“every evening”。它目前还不能自动开始：需要它工作时，请给它发消息。",
      until:
        "你提到了“every evening”。在你给它安排重复任务之前，它只在你给它发消息时工作。",
      notYourOwn: "这类任务不会使用你自己的 Sample Shop。",
      set: "设置时间: every evening",
      repeats: "重复",
      done: "它已有重复任务。",
      hide: "隐藏",
      has: "这项工作需要的内容已齐全",
      needs: "提供这项工作需要的内容",
    },
  }[language];

  test(`a time that was named is on the card, with nothing to press, ${language} @phone`, async ({
    page,
    baseURL,
  }) => {
    test.setTimeout(60_000);
    const { open } = await arrange(page, baseURL!, shop(), {
      copy,
      needs: [{ time: "every evening" }],
    });
    await open();
    const row = card(page).getByRole("listitem");
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(said.title);
    await expect(row).toContainText(said.text);
    await expect(card(page).getByRole("button")).toHaveText([said.hide]);
    await atEverySize(page, async () => {
      expect(await wide(page)).toBeLessThanOrEqual(0);
      expect(await cutOff(card(page))).toEqual([]);
    });
    await picture(page, `time-${language}`, { shows: row });
  });

  test(`a time that was named leads to a task that repeats, ${language} @phone`, async ({
    page,
    baseURL,
  }) => {
    test.setTimeout(60_000);
    const tasks: object[] = [];
    const { open } = await arrange(
      page,
      baseURL!,
      shop({ state: "in-use", choice: "without", ...connected }),
      { copy, needs: [LIST, NEED, { time: "every evening" }], tasks },
    );
    await open();
    const row = card(page).getByRole("listitem").filter({
      hasText: said.title,
    });
    await expect(row).toContainText(said.until);
    await expect(row).toContainText(said.notYourOwn);
    const set = row.getByRole("link", { name: said.set });
    await atEverySize(page, async (small) => {
      expect(await wide(page)).toBeLessThanOrEqual(0);
      expect(await cutOff(card(page))).toEqual([]);
      await set.evaluate((link) => link.scrollIntoView({ block: "center" }));
      await expectPressableTarget(set, small ? 36 : 24);
    });
    await picture(page, `time-set-${language}`, { shows: row });
    await set.click();
    await expect(page).toHaveURL(/assignment=new&when=repeats/);
    await expect(
      page.getByRole("radio", { name: said.repeats, exact: true }),
    ).toBeChecked();
    // The synth is the one that does it.
    await expect(
      page.locator("select option:checked", { hasText: "Gardener" }),
    ).toHaveCount(1);
    await picture(page, `time-form-${language}`);
    // Its task is there, and the person comes back.
    tasks.push({ id: "t1", schedule_type: "cron", withdrawn: null });
    await page.goBack();
    await expect(row).toContainText(said.done);
    await expect(set).toHaveCount(0);
    await picture(page, `time-done-${language}`, { shows: row });
  });

  test(`the settings begin with the card, which stays, ${language} @phone @workspace-smoke`, async ({
    page,
    baseURL,
    isMobile,
  }) => {
    test.setTimeout(90_000);
    const { now } = await arrange(
      page,
      baseURL!,
      shop({ state: "in-use", choice: "without", ...connected }),
      {
        copy,
        sharing: "shared",
        needs: [LIST, FORM, NEED, { time: "every evening" }],
      },
    );
    await page.goto(SETTINGS);
    await expect(
      page.getByRole("region", { name: said.needs, exact: true }),
    ).toBeVisible();
    // Neither what goes with a message nor a time, and no way to put it away.
    await expect(card(page).getByRole("listitem")).toHaveCount(2);
    await expect(
      card(page).getByRole("button", { name: said.hide }),
    ).toHaveCount(0);
    await atEverySize(page, async (small) => {
      expect(await wide(page)).toBeLessThanOrEqual(0);
      expect(await cutOff(card(page))).toEqual([]);
      for (const control of await card(page)
        .locator("button:not([data-slot=switch])")
        .all()) {
        const inText = (await control.getAttribute("data-variant")) === "link";
        await expectPressableTarget(
          control,
          small && isMobile && !inText ? 44 : 24,
        );
      }
    });
    await picture(page, `settings-${language}`);
    now.row = shop({ state: "not-connected" });
    await page.reload();
    await expect(
      card(page).getByRole("button", { name: copy.connect }),
    ).toBeVisible();
  });
}

test("the card in the settings and the connections below it show the same @phone", async ({
  page,
  baseURL,
}) => {
  await arrange(
    page,
    baseURL!,
    shop({ state: "in-use", choice: "without", ...connected }),
  );
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(
    synthURL(SYNTH, { tab: "settings", section: "my-connections" }),
  );
  const above = page.getByRole("region", {
    name: "It has what this job needs",
  });
  const switches = page.getByRole("switch");
  await expect(switches).toHaveCount(2);
  await above.getByRole("switch").press("Space");
  await expect(card(page)).toHaveAccessibleName("Give it what this job needs");
  for (const one of await switches.all()) await expect(one).not.toBeChecked();
  await expect(card(page).getByRole("switch")).toBeFocused();
  await switches.last().press("Space");
  await expect(above).toBeVisible();
  for (const one of await switches.all()) await expect(one).toBeChecked();
});

test("back from a sign-in that began in the settings, the card there tells of it @phone", async ({
  page,
  baseURL,
}) => {
  const { now, writes } = await arrange(page, baseURL!, shop(), {
    returned: {
      service_id: "sample-shop",
      scope: "personal",
      outcome: "connected",
      detail: null,
      synth: { id: SYNTH, name: "Gardener" },
      switched_on: true,
    },
  });
  await page.goto(SETTINGS);
  await card(page).getByRole("button", { name: words.en.connect }).click();
  await page
    .getByRole("dialog", { name: words.en.question })
    .getByRole("button", { name: words.en.next, exact: true })
    .click();
  await expect(page.getByText("Allow it?")).toBeVisible();
  expect(JSON.parse(writes[0]!)).toMatchObject({
    return_to: SETTINGS,
    synth: SYNTH,
  });
  now.row = shop({ state: "in-use", choice: "without", ...connected });
  await page.goto(`${SETTINGS}&connection_return=1`);
  await expect(card(page).getByRole("status")).toContainText(
    "Sample Shop is connected as toni@example.com. Gardener can use it from your next message on.",
  );
});
