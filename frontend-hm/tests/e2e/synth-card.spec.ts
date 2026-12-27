import { expect, test, type Page, type Route } from "@playwright/test";

import {
  agent,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

import { savedOffer } from "./utils/connection-offer";

/** The first conversation: the shorter welcome and what the job still needs. */

const path = `/workspace/chats/${MOCK_THREAD_ID}`;
const FIRST = "Go through the list of seeds and say what to sow. ";
const NEEDS = [
  { file: { en: "A seed list", zh: "一份种子清单" }, for: "message" as const },
  { file: { en: "A garden plan", zh: "一张菜园图" }, for: "library" as const },
];

type Job = NonNullable<ReturnType<typeof agent>["job"]>;

async function arrange(
  page: Page,
  {
    start = true,
    job = {} as Partial<Job>,
    claim = Promise.resolve(),
    messages = [] as unknown[],
  } = {},
) {
  const state = await setupAgents(page, {
    messages,
    instance: agent({
      name: "Gardener",
      sharing: "private",
      memory_enabled: true,
      job: {
        needs: NEEDS,
        first: { en: FIRST, zh: "看看种子清单。" },
        conversation: null,
        given: {},
        hidden: false,
        ...job,
      },
    }),
  });
  if (start) state.feature.synth_start = true;
  const saves: string[] = [];
  await page.route("**/api/agent-instances/*/job/**", async (route) => {
    const request = route.request();
    const part = new URL(request.url()).pathname.split("/job/")[1]!;
    const body = request.postDataJSON() as {
      thread_id?: string;
      name?: string;
    } | null;
    if (part === "conversation") await claim;
    saves.push(`${request.method()} ${part}`);
    const kept = state.instance.job!;
    if (part === "conversation") kept.conversation ??= body!.thread_id!;
    else if (part === "hidden") kept.hidden = true;
    else {
      const number = part.split("/")[1]!;
      if (request.method() === "PUT") kept.given[number] = body!.name!;
      else delete kept.given[number];
    }
    return part === "conversation"
      ? route.fulfill({ json: { conversation: kept.conversation } })
      : route.fulfill({ status: 204 });
  });
  await page.route("**/api/agent-instances/*/home/operations", (route) => {
    const body = route.request().postDataJSON() as { path: string };
    state.files = state.files.filter((file) => file.path !== body.path);
    return route.fulfill({ json: { complete: true, path: body.path } });
  });
  return { state, saves };
}

const card = (page: Page) =>
  page.getByRole("region", { name: "Give it what this job needs" });
const box = (page: Page) => page.locator("textarea[name='message']");
const add = (page: Page, need: string) =>
  page.getByRole("button", { name: `Add a file: ${need}` });
const file = (name: string) => ({
  name,
  mimeType: "text/plain",
  buffer: Buffer.from("Beans"),
});

async function choose(page: Page, need: string, name: string) {
  const chooser = page.waitForEvent("filechooser");
  await add(page, need).click();
  await (await chooser).setFiles(file(name));
}

test("the welcome is short, the first message is written and the card stands under it @phone", async ({
  page,
}) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await expect(
    page.getByRole("heading", { name: "Gardener is ready" }),
  ).toBeVisible();
  await expect(
    page.getByText(
      "It remembers from one conversation to the next. Only you can use it.",
    ),
  ).toBeVisible();
  await expect(box(page)).toHaveValue(FIRST);
  await expect(card(page)).toContainText(
    "Gardener gets it with your message. When you have a newer one, attach that.",
  );
  await expect(card(page)).toContainText(
    "It keeps the file for every conversation.",
  );
  for (const gone of [/Company shared/, /Assignments tab/, /never be shared/])
    await expect(
      page.getByRole("main").locator("section").first(),
    ).not.toContainText(gone);
  await expect(page.getByText("A first message is ready")).toHaveCount(0);
  await expect.poll(() => saves).toEqual(["PUT conversation"]);
});

test("closed, the released welcome and message stay and there is no card", async ({
  page,
}) => {
  const { saves } = await arrange(page, { start: false });
  await page.goto(path + "?welcome=1");
  await expect(box(page)).toHaveValue(/Please give a short introduction/);
  await expect(card(page)).toHaveCount(0);
  expect(saves).toEqual([]);
});

test("a file for the message is attached, then held by the conversation @phone", async ({
  page,
}) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "note.txt");
  await expect(card(page)).toContainText(
    "note.txt is attached to your message below.",
  );
  await expect.poll(() => saves).toContain("PUT files/0");
  await expect(add(page, "A seed list")).toHaveCount(0);
  await box(page).press("Enter");
  await expect(card(page)).toContainText(
    "It has note.txt for this conversation. Attach it again in another one.",
  );
});

test("a file chosen before the conversation is claimed is noted after it", async ({
  page,
}) => {
  let release: () => void = () => undefined;
  const claim = new Promise<void>((done) => (release = done));
  const { saves } = await arrange(page, { claim });
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "note.txt");
  // Long enough for a save that does not wait.
  await page.waitForTimeout(500);
  expect(saves).toEqual([]);
  release();
  await expect.poll(() => saves).toContain("PUT files/0");
  expect(saves.at(-1)).toBe("PUT files/0");
  expect(saves[0]).toBe("PUT conversation");
});

test("a file taken off the message is asked for again", async ({ page }) => {
  await arrange(page);
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "note.txt");
  await expect(add(page, "A seed list")).toHaveCount(0);
  await page
    .getByRole("button", { name: /^Remove/ })
    .first()
    .click();
  await expect(add(page, "A seed list")).toBeVisible();
});

test("a file to keep goes into the library and can be taken out @phone", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await choose(page, "A garden plan", "plan.txt");
  await expect(card(page)).toContainText(
    "It has plan.txt, in every conversation.",
  );
  expect(state.files.map((one) => one.path)).toEqual(["plan.txt"]);
  await page.getByRole("button", { name: "Remove: A garden plan" }).click();
  const question = page.getByRole("dialog");
  await expect(question).toContainText("plan.txt");
  await question.getByRole("button", { name: "Cancel" }).click();
  expect(state.files).toHaveLength(1);
  await page.getByRole("button", { name: "Remove: A garden plan" }).click();
  await question.getByRole("button", { name: /Delete|Remove/ }).click();
  await expect(add(page, "A garden plan")).toBeVisible();
  expect(state.files).toEqual([]);
  expect(saves).toContain("DELETE files/1");
});

test("a noted file that was removed under Files is asked for again", async ({
  page,
}) => {
  await arrange(page, {
    job: { conversation: MOCK_THREAD_ID, given: { "1": "plan.txt" } },
  });
  await page.goto(path);
  await expect(add(page, "A garden plan")).toBeVisible();
  await expect(card(page)).not.toContainText("plan.txt");
});

test("when all is there the card says so, and not on the next visit", async ({
  page,
}) => {
  await arrange(page, { job: { needs: [NEEDS[1]!] } });
  await page.goto(path + "?welcome=1");
  await choose(page, "A garden plan", "plan.txt");
  await expect(
    page.getByRole("region", { name: "It has what this job needs" }),
  ).toBeVisible();
  await page.reload();
  await expect(box(page)).toBeEditable();
  await expect(
    page.getByRole("heading", { name: "Gardener is ready" }),
  ).toBeVisible();
  await page.waitForTimeout(1000);
  await expect(page.getByRole("region", { name: /job needs/ })).toHaveCount(0);
});

test("put away, the card is gone for good", async ({ page }) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await card(page).getByRole("button", { name: "Hide this" }).click();
  await expect(card(page)).toHaveCount(0);
  await expect.poll(() => saves).toContain("PUT hidden");
  await page.reload();
  await expect(box(page)).toBeEditable();
  await page.waitForTimeout(1000);
  await expect(card(page)).toHaveCount(0);
});

test("with messages there, the card sits below the last reply", async ({
  page,
}) => {
  await arrange(page, {
    job: { conversation: MOCK_THREAD_ID },
    messages: [
      { type: "human", id: "q1", content: "What do I sow?" },
      { type: "ai", id: "a1", content: "Sow the beans first." },
      { type: "human", id: "q2", content: "And after that?" },
      { type: "ai", id: "a2", content: "Then the peas, in April." },
    ],
  });
  await page.goto(path);
  const newest = page.getByText("Then the peas, in April.");
  await expect(newest).toBeVisible();
  await expect(card(page)).toBeVisible();
  await expect
    .poll(async () => {
      const [answer, below] = [
        await newest.boundingBox(),
        await card(page).boundingBox(),
      ];
      return below!.y - (answer!.y + answer!.height);
    })
    .toBeGreaterThanOrEqual(0);
});

test("the card is in the first conversation alone, under the newest answer", async ({
  page,
}) => {
  await arrange(page, { job: { conversation: "another" } });
  await page.goto(path);
  await expect(box(page)).toBeEditable();
  await page.waitForTimeout(1000);
  await expect(card(page)).toHaveCount(0);
});

test("a shared synth nobody has yet offers to share it", async ({ page }) => {
  const { state } = await arrange(page);
  state.instance = { ...state.instance, sharing: "shared" };
  await page.goto(path + "?welcome=1");
  await expect(page.getByText("You haven't shared it yet.")).toBeVisible();
  await page.getByRole("button", { name: "Share it" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("in Chinese @phone", async ({ page, baseURL }) => {
  await arrange(page);
  await page
    .context()
    .addCookies([{ name: "locale", value: "zh-CN", url: baseURL! }]);
  await page.goto(path + "?welcome=1");
  await expect(box(page)).toHaveValue("看看种子清单。");
  await expect(
    page.getByRole("region", { name: "提供这项工作需要的内容" }),
  ).toContainText("一份种子清单");
});

test("an upload goes on when the first message is sent meanwhile", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  let release: () => void = () => undefined;
  state.uploadGate = new Promise<void>((done) => (release = done));
  await page.goto(path + "?welcome=1");
  await choose(page, "A garden plan", "plan.txt");
  await box(page).press("Enter");
  await expect(
    page.getByRole("heading", { name: "Gardener is ready" }),
  ).toHaveCount(0);
  release();
  await expect.poll(() => saves).toContain("PUT files/1");
  await expect(card(page)).toContainText(
    "It has plan.txt, in every conversation.",
  );
});

test("a library with no room says so in the row", async ({ page }) => {
  const { state, saves } = await arrange(page);
  state.uploadRefusal = "files-full";
  await page.goto(path + "?welcome=1");
  await choose(page, "A garden plan", "plan.txt");
  await expect(card(page)).toContainText("plan.txt");
  await expect(card(page)).toContainText(/full/i);
  await expect(add(page, "A garden plan")).toBeVisible();
  expect(saves).not.toContain("PUT files/1");
});

for (const [width, size] of [
  [360, 100],
  [720, 200],
  [320, 200],
] as const)
  test(`nothing is cut off at ${width} px and ${size}% text`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    await arrange(page, { job: { given: { "1": "a".repeat(200) + ".txt" } } });
    await page.goto(path + "?welcome=1");
    await page.addStyleTag({ content: `html { font-size: ${size}% }` });
    await expect(card(page)).toBeVisible();
    const over = await card(page).evaluate((element) =>
      [element, element.closest("section:not([aria-label])")].map(
        (one) => (one?.scrollWidth ?? 0) - (one?.clientWidth ?? 0),
      ),
    );
    expect(over).toEqual([0, 0]);
    // No control sticks out of the card.
    const out = await card(page).evaluate((element) => {
      const { right } = element.getBoundingClientRect();
      return [...element.querySelectorAll("button")].filter(
        (button) => button.getBoundingClientRect().right > right,
      ).length;
    });
    expect(out).toBe(0);
    await page.screenshot({ path: `test-results/card-${width}.png` });
  });

test("a colleague gets no card", async ({ page }) => {
  const { state, saves } = await arrange(page);
  state.instance = {
    ...state.instance,
    owner_id: "somebody-else",
    access: "shared",
    sharing: "shared",
  };
  await page.goto(path);
  await expect(box(page)).toBeEditable();
  await page.waitForTimeout(1000);
  await expect(card(page)).toHaveCount(0);
  expect(saves).toEqual([]);
});

test("a removed file added again under its name is found", async ({ page }) => {
  await arrange(page, {
    job: { conversation: MOCK_THREAD_ID, given: { "1": "plan.txt" } },
  });
  await page.goto(path);
  await expect(add(page, "A garden plan")).toBeVisible();
  await choose(page, "A garden plan", "plan.txt");
  await expect(card(page)).toContainText(
    "It has plan.txt, in every conversation.",
  );
});

test("an oversized library file is reported on its own row", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  state.uploadRefusal = "file-too-large";
  await page.goto(path + "?welcome=1");
  await choose(page, "A garden plan", "plan.txt");
  await expect(card(page)).toContainText("plan.txt is larger than 64");
  await expect(add(page, "A garden plan")).toBeVisible();
  expect(saves).not.toContain("PUT files/1");
});

/** The card stands as before the choice: it asks, and nothing was saved. */
async function stillAsks(page: Page, saves: string[]) {
  await expect(add(page, "A seed list")).toBeVisible();
  await expect(card(page)).toContainText("Gardener gets it with your message.");
  await expect(card(page)).not.toContainText("seeds.txt");
  expect(saves).not.toContain("PUT files/0");
}

for (const [refusal, reason] of [
  ["file-too-large", "seeds.txt is larger than 64 MiB"],
  ["file-write-failed", "seeds.txt could not be saved."],
] as const)
  test(`a message file refused as ${refusal} leaves its row asking @phone`, async ({
    page,
  }) => {
    const { state, saves } = await arrange(page);
    state.uploadRefusal = refusal;
    await page.goto(path + "?welcome=1");
    await choose(page, "A seed list", "seeds.txt");
    // Said once, by the message box.
    const said = page.getByRole("alert").filter({ hasText: reason });
    await expect(said).toHaveCount(1);
    await stillAsks(page, saves);
    await expect(page.getByText(reason)).toHaveCount(1);
    // On a phone the message box covers the row until it is scrolled up.
    await add(page, "A seed list").evaluate((button) =>
      button.closest("li")!.scrollIntoView({ block: "start" }),
    );
    await page.screenshot({
      path: `test-results/card-refused-${refusal}-${test.info().project.name}.png`,
    });
  });

test("a second try that the message box takes is noted", async ({ page }) => {
  const { state, saves } = await arrange(page);
  state.uploadRefusal = "file-write-failed";
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "seeds.txt");
  const retry = page.getByRole("button", { name: /try again|retry/i });
  await expect(retry).toBeVisible();
  await stillAsks(page, saves);
  state.uploadRefusal = null;
  await retry.click();
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
  await expect.poll(() => saves).toContain("PUT files/0");
});

test("a message that takes no more files leaves the row asking", async ({
  page,
}) => {
  const { saves } = await arrange(page);
  await page.route("**/api/threads/*/uploads/limits", (route) =>
    route.fulfill({
      json: { max_files: 0, max_file_size: 100, max_total_size: 100 },
    }),
  );
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "seeds.txt");
  await expect(page.getByText("1 file was not added.")).toBeVisible();
  await stillAsks(page, saves);
});

test("an app bundle chosen for a row leaves it asking", async ({ page }) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  const chooser = page.waitForEvent("filechooser");
  await add(page, "A seed list").click();
  await (
    await chooser
  ).setFiles({
    name: "Seeds.app",
    mimeType: "",
    buffer: Buffer.from("x"),
  });
  await expect(page.getByText(/\.app bundles can't be uploaded/)).toBeVisible();
  await stillAsks(page, saves);
});

test("of several files only one that was taken is noted", async ({ page }) => {
  const { state, saves } = await arrange(page);
  await page.route(/\/files\/operations\?/, (route) =>
    route.request().postDataBuffer()?.includes('filename="bad.txt"')
      ? route.fulfill({ status: 413, json: { reason: "file-too-large" } })
      : route.fallback(),
  );
  await page.goto(path + "?welcome=1");
  const chooser = page.waitForEvent("filechooser");
  await add(page, "A seed list").click();
  await (await chooser).setFiles([file("bad.txt"), file("good.txt")]);
  await expect.poll(() => saves).toContain("PUT files/0");
  expect(state.instance.job!.given["0"]).toBe("good.txt");
  await expect(card(page)).toContainText(
    "good.txt is attached to your message below.",
  );
});

test("a message file counts once it is there, and not if removed before", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  let done: () => void = () => undefined;
  state.uploadGate = new Promise<void>((resolve) => (done = resolve));
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "seeds.txt");
  // The upload is at the server, which has not answered.
  await expect.poll(() => state.writes.length).toBe(1);
  await stillAsks(page, saves);
  await page.locator("form").getByRole("button", { name: "Cancel" }).click();
  done();
  await expect(page.getByTitle("seeds.txt")).toHaveCount(0);
  await stillAsks(page, saves);
});

/** Pastes a file into the message box, as from the clipboard. */
const paste = (page: Page, name: string) =>
  box(page).evaluate((element, name) => {
    const data = new DataTransfer();
    data.items.add(new File(["Beans"], name, { type: "text/plain" }));
    element.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: data,
        bubbles: true,
        cancelable: true,
      }),
    );
  }, name);

test("a pasted message file is noted once the message box has it @phone", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await expect.poll(() => saves).toContain("PUT conversation");
  await paste(page, "seeds.txt");
  await expect.poll(() => saves).toContain("PUT files/0");
  expect(state.instance.job!.given["0"]).toBe("seeds.txt");
});

for (const refusal of ["file-too-large", "file-write-failed"] as const)
  test(`a pasted message file refused as ${refusal} is not noted @phone`, async ({
    page,
  }) => {
    const { state, saves } = await arrange(page);
    state.uploadRefusal = refusal;
    await page.goto(path + "?welcome=1");
    await expect.poll(() => saves).toContain("PUT conversation");
    await paste(page, "seeds.txt");
    await expect(
      page.getByRole("alert").filter({ hasText: "seeds.txt" }),
    ).toBeVisible();
    await stillAsks(page, saves);
  });

test("a pasted file removed before it is there is not noted", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  let done: () => void = () => undefined;
  state.uploadGate = new Promise<void>((resolve) => (done = resolve));
  await page.goto(path + "?welcome=1");
  await expect.poll(() => saves).toContain("PUT conversation");
  await paste(page, "seeds.txt");
  await expect.poll(() => state.writes.length).toBe(1);
  await stillAsks(page, saves);
  await page.locator("form").getByRole("button", { name: "Cancel" }).click();
  done();
  await expect(page.getByTitle("seeds.txt")).toHaveCount(0);
  await stillAsks(page, saves);
});

/** A conversation whose answer is still being written, until ``finish``. */
async function answering(page: Page, job: Partial<Job> = {}) {
  const run = "00000000-0000-0000-0000-000000000093";
  const asked = { type: "human", id: "q1", content: "What do I sow?" };
  const { state, saves } = await arrange(page, {
    job: { conversation: MOCK_THREAD_ID, ...job },
    messages: [asked],
  });
  Object.assign(state.feature, { run_inputs: true });
  let stream: Route | undefined;
  let active: string | null = run;
  let queued = 0;
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
    route.fulfill({
      json: { items: [], active_run_id: active, active_run_modes: ["queue"] },
    }),
  );
  await page.route(`**/threads/${MOCK_THREAD_ID}/runs/${run}`, (route) =>
    route.fulfill({
      json: {
        run_id: run,
        thread_id: MOCK_THREAD_ID,
        assistant_id: "lead_agent",
        status: active ? "running" : "success",
        metadata: {},
        kwargs: {},
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    }),
  );
  await page.route(`**/runs/${run}/stream*`, (route) => {
    stream = route;
  });
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/runs/${run}/inputs`,
    (route) => {
      queued++;
      return route.fulfill({
        json: {
          id: "00000000-0000-0000-0000-000000000094",
          target_run_id: run,
          message_id: "q2",
          text: "Here it is.",
          mode: "queue",
          status: "pending",
          created_at: "2026-01-01T00:00:01Z",
        },
      });
    },
  );
  await page.goto(path);
  await expect.poll(() => stream !== undefined).toBe(true);
  /** Ends the answer; *then* is what stands in the conversation afterwards. */
  const finish = async (...then: object[]) => {
    active = null;
    await stream!.fulfill({
      contentType: "text/event-stream",
      body:
        `event: metadata\ndata: ${JSON.stringify({ run_id: run, thread_id: MOCK_THREAD_ID })}\n\n` +
        `event: values\ndata: ${JSON.stringify({ messages: [asked, ...then] })}\n\n` +
        "event: end\ndata: {}\n\n",
    });
  };
  return { state, saves, finish, queued: () => queued };
}

test("a file held back during an answer is noted once it is saved", async ({
  page,
}) => {
  const { state, saves, finish } = await answering(page);
  await choose(page, "A seed list", "seeds.txt");
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
  expect(state.writes).toEqual([]);
  expect(saves).not.toContain("PUT files/0");
  await finish();
  await expect.poll(() => saves).toContain("PUT files/0");
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
});

test("a held file refused when the answer ends leaves no record", async ({
  page,
}) => {
  const { state, saves, finish } = await answering(page);
  state.uploadRefusal = "file-too-large";
  await choose(page, "A seed list", "seeds.txt");
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
  await finish();
  await expect(
    page.getByRole("alert").filter({ hasText: "seeds.txt" }),
  ).toBeVisible();
  await stillAsks(page, saves);
  expect(state.instance.job!.given).toEqual({});
});

test("a held file is not recorded when the page is loaded anew", async ({
  page,
}) => {
  const { state, saves } = await answering(page);
  await choose(page, "A seed list", "seeds.txt");
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
  await page.reload();
  await expect(add(page, "A seed list")).toBeVisible();
  expect(saves).not.toContain("PUT files/0");
  expect(state.instance.job!.given).toEqual({});
});

test("a held file that is queued is noted once it stands in the conversation", async ({
  page,
}) => {
  const { saves, finish, queued } = await answering(page);
  await choose(page, "A seed list", "seeds.txt");
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
  await box(page).fill("Here it is.");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect.poll(queued).toBe(1);
  // Out of the message box, and not yet in the conversation.
  await expect(add(page, "A seed list")).toBeVisible();
  expect(saves).not.toContain("PUT files/0");
  await finish({
    type: "human",
    id: "q2",
    content: "Here it is.",
    additional_kwargs: { files: [{ filename: "seeds.txt", size: 5 }] },
  });
  await expect.poll(() => saves).toContain("PUT files/0");
  await expect(card(page)).toContainText(
    "It has seeds.txt for this conversation.",
  );
});

/** Two files for a message: nothing but a row's button says which one a file is. */
const TWO = [
  NEEDS[0]!,
  { file: { en: "A price list", zh: "一份价目表" }, for: "message" as const },
];

for (const then of ["cancelled", "left open"] as const)
  test(`a picture pasted after the window was ${then} is not the file asked for`, async ({
    page,
  }) => {
    const { saves } = await arrange(page, { job: { needs: TWO } });
    await page.goto(path + "?welcome=1");
    const chooser = page.waitForEvent("filechooser");
    await add(page, "A seed list").click();
    const input = (await chooser).element();
    // A browser that says nothing about a cancelled window still sees the paste.
    if (then === "cancelled") await input.dispatchEvent("cancel");
    await box(page).evaluate((element) => {
      const data = new DataTransfer();
      data.items.add(new File(["x"], "image.png", { type: "image/png" }));
      element.dispatchEvent(
        new ClipboardEvent("paste", {
          clipboardData: data,
          bubbles: true,
          cancelable: true,
        }),
      );
    });
    await expect(page.getByTitle("image.png")).toBeVisible();
    await page.waitForTimeout(500);
    expect(saves).toEqual(["PUT conversation"]);
  });

test("what was in the message before is not taken up once it is sent", async ({
  page,
}) => {
  const { saves } = await arrange(page, { job: { needs: TWO } });
  await page.goto(path + "?welcome=1");
  const chooser = page.waitForEvent("filechooser");
  await add(page, "A seed list").click();
  await (await chooser).element().dispatchEvent("cancel");
  await box(page).evaluate((element) => {
    const data = new DataTransfer();
    data.items.add(new File(["x"], "private.png", { type: "image/png" }));
    element.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: data,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  await expect(page.getByTitle("private.png")).toBeVisible();
  await choose(page, "A price list", "prices.txt");
  await expect.poll(() => saves).toContain("PUT files/1");
  await box(page).press("Enter");
  // The card moves under the messages.
  await expect(
    page.getByRole("heading", { name: "Gardener is ready" }),
  ).toHaveCount(0);
  await page.waitForTimeout(1000);
  expect(saves).not.toContain("PUT files/0");
  await expect(add(page, "A seed list")).toBeVisible();
});

/** A file of the person's own, taken from the paper clip's "From My files". */
async function fromMyFiles(page: Page) {
  await page.route("**/api/files", (route) =>
    route.fulfill({
      json: {
        files: [
          {
            path: "Estimate.pdf",
            name: "Estimate.pdf",
            size: 5,
            modified: 1730000000,
            virtual_path: "/mnt/user-data/files/Estimate.pdf",
            url: "/api/files/Estimate.pdf",
          },
        ],
        count: 1,
        truncated: false,
      },
    }),
  );
  await page.route("**/files/from-conversation*", (route) =>
    route.fulfill({
      json: {
        filename: "Estimate.pdf",
        virtual_path: "/mnt/user-data/uploads/Estimate.pdf",
        sha256: "b".repeat(64),
        size: 5,
      },
    }),
  );
  await page.getByTestId("add-attachments-button").click();
  await page.getByRole("button", { name: "From My files" }).click();
  await page.getByRole("button", { name: "Estimate.pdf" }).click();
  await page.getByRole("button", { name: "Give the file" }).click();
  await expect(
    page.getByRole("button", { name: "Remove Estimate.pdf" }),
  ).toBeVisible();
}

test("with one row for the message, a file from My files is it", async ({
  page,
}) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await expect(add(page, "A seed list")).toBeVisible();
  await fromMyFiles(page);
  await expect.poll(() => saves).toContain("PUT files/0");
  await expect(card(page)).toContainText(
    "Estimate.pdf is attached to your message below.",
  );
});

test("with one row for the message, a file from a conversation is it", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  await page.route("**/api/threads/search", (route) =>
    route.fulfill({
      json: [
        {
          thread_id: "planning",
          values: { title: "Planning" },
          metadata: {},
          agent_instance: { id: state.instance.id, name: "Gardener" },
        },
      ],
    }),
  );
  await page.route("**/api/threads/planning/presented-files?*", (route) =>
    route.fulfill({
      json: {
        files: [
          {
            run_id: "run-1",
            path: "/mnt/user-data/outputs/beans.txt",
            filename: "beans.txt",
            size: 5,
            available: true,
            modified: null,
          },
        ],
        has_more: false,
        next_before_run_id: null,
        next_before_created_at: null,
      },
    }),
  );
  await page.route("**/files/from-conversation*", (route) =>
    route.fulfill({
      json: {
        filename: "beans.txt",
        virtual_path: "/mnt/user-data/uploads/beans.txt",
        sha256: "b".repeat(64),
        size: 5,
      },
    }),
  );
  await page.goto(path + "?welcome=1");
  await expect(add(page, "A seed list")).toBeVisible();
  await page.getByTestId("add-attachments-button").click();
  await page.getByRole("button", { name: "From a conversation" }).click();
  await page.getByRole("button", { name: "Planning" }).click();
  await page.getByRole("button", { name: /beans.txt/ }).click();
  await page.getByRole("button", { name: "Give the file" }).click();
  await expect.poll(() => saves).toContain("PUT files/0");
  await expect(card(page)).toContainText(
    "beans.txt is attached to your message below.",
  );
});

test("with two rows, a file from My files is neither, also after the message is sent", async ({
  page,
}) => {
  const { saves } = await arrange(page, { job: { needs: TWO } });
  await page.goto(path + "?welcome=1");
  await expect(add(page, "A seed list")).toBeVisible();
  await fromMyFiles(page);
  await choose(page, "A price list", "prices.txt");
  await expect.poll(() => saves).toContain("PUT files/1");
  await box(page).press("Enter");
  await expect(
    page.getByRole("heading", { name: "Gardener is ready" }),
  ).toHaveCount(0);
  await page.waitForTimeout(1000);
  expect(saves).not.toContain("PUT files/0");
});

/** An answer that offers to connect a service: the way a page is left and left again. */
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
];

test("what a sign-in's return puts back into the message is never taken up", async ({
  page,
}) => {
  const vendor = "https://signin.example.test/authorize";
  const { saves } = await arrange(page, {
    job: { needs: TWO },
    messages: OFFER,
  });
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
    route.fulfill({ json: { authorize_url: vendor } }),
  );
  // Saved under its own name, so that the two can be told apart afterwards.
  const names = ["private.png", "prices.txt"];
  await page.route(/\/conversations\/[^/]+\/files\/operations/, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const name = names.shift()!;
    return route.fulfill({
      json: {
        path: `uploads/${name}`,
        sandbox_path: `/mnt/spaces/home/conversations/${MOCK_THREAD_ID}/uploads/${name}`,
        size: 1,
        sha256: "f".repeat(64),
        deduplicated: false,
      },
    });
  });
  await page.route(vendor, (route) =>
    route.fulfill({ contentType: "text/html", body: "<h1>Sign in there</h1>" }),
  );
  await page.goto(path);
  await expect(add(page, "A seed list")).toBeVisible();
  await box(page).evaluate((element) => {
    const data = new DataTransfer();
    data.items.add(new File(["x"], "private.png", { type: "image/png" }));
    element.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: data,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  await choose(page, "A price list", "prices.txt");
  await expect.poll(() => saves).toContain("PUT files/1");
  await savedOffer(page, "Sample Mail")
    .getByRole("button", { name: "Connect", exact: true })
    .click();
  await expect(page.getByText("Sign in there")).toBeVisible();
  await page.goto(path);
  await expect(
    page.getByRole("button", { name: "Remove private.png" }),
  ).toBeVisible();
  // Long enough for a note that should not be made.
  await page.waitForTimeout(1000);
  expect(saves).not.toContain("PUT files/0");
  await expect(card(page)).toContainText("prices.txt is attached");
  await expect(add(page, "A seed list")).toBeVisible();
});

test("a refused Hide this says so and the card stays", async ({ page }) => {
  await arrange(page);
  await page.route("**/api/agent-instances/*/job/hidden", (route) =>
    route.fulfill({ status: 500, json: { detail: "no" } }),
  );
  await page.goto(path + "?welcome=1");
  await card(page).getByRole("button", { name: "Hide this" }).click();
  await expect(card(page).getByRole("alert")).toHaveText(
    "That could not be saved. Try again.",
  );
});

test("a file whose upload the page left is asked for again", async ({
  page,
}) => {
  const { state, saves } = await arrange(page);
  state.uploadGate = new Promise<void>(() => undefined);
  await page.goto(path + "?welcome=1");
  await choose(page, "A garden plan", "plan.txt");
  await expect.poll(() => state.writes.length).toBe(1);
  state.uploadGate = null;
  await page.goto(path);
  await expect(add(page, "A garden plan")).toBeVisible();
  await expect(card(page)).not.toContainText("It has plan.txt");
  expect(saves).not.toContain("PUT files/1");
});

const clip = (page: Page, name: string) =>
  page
    .locator("input[type='file'][multiple]")
    .first()
    .setInputFiles(file(name));

test("with one row for the message, a file from the paper clip is it", async ({
  page,
}) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await expect(add(page, "A seed list")).toBeVisible();
  await clip(page, "seeds.txt");
  await expect.poll(() => saves).toContain("PUT files/0");
  await expect(card(page)).toContainText(
    "seeds.txt is attached to your message below.",
  );
});

test("with two rows, a file from the paper clip is neither", async ({
  page,
}) => {
  const { saves } = await arrange(page, { job: { needs: TWO } });
  await page.goto(path + "?welcome=1");
  await expect(add(page, "A seed list")).toBeVisible();
  await clip(page, "seeds.txt");
  await expect(page.getByTitle("seeds.txt")).toBeVisible();
  await page.waitForTimeout(500);
  expect(saves).toEqual(["PUT conversation"]);
});

for (const way of ["paste", "drop"] as const)
  test(`with one row for the message, a file by ${way} is it`, async ({
    page,
  }) => {
    const { saves } = await arrange(page);
    await page.goto(path + "?welcome=1");
    await expect(add(page, "A seed list")).toBeVisible();
    await box(page).evaluate((element, way) => {
      const data = new DataTransfer();
      data.items.add(new File(["x"], "seeds.png", { type: "image/png" }));
      element.dispatchEvent(
        way === "paste"
          ? new ClipboardEvent("paste", {
              clipboardData: data,
              bubbles: true,
              cancelable: true,
            })
          : new DragEvent("drop", {
              dataTransfer: data,
              bubbles: true,
              cancelable: true,
            }),
      );
    }, way);
    await expect.poll(() => saves).toContain("PUT files/0");
  });

test("a refused file ends the press, so the next one is not taken for that row", async ({
  page,
}) => {
  const { saves } = await arrange(page, { job: { needs: TWO } });
  await page.goto(path + "?welcome=1");
  const chooser = page.waitForEvent("filechooser");
  await add(page, "A seed list").click();
  await (
    await chooser
  ).setFiles({ name: "Seeds.app", mimeType: "", buffer: Buffer.from("x") });
  await clip(page, "private.txt");
  await expect(page.getByTitle("private.txt")).toBeVisible();
  await page.waitForTimeout(1000);
  expect(saves).toEqual(["PUT conversation"]);
});

test("a file pasted behind a chosen skill is one the person attached", async ({
  page,
}) => {
  const { saves } = await arrange(page);
  await page.goto(path + "?welcome=1");
  await expect(add(page, "A seed list")).toBeVisible();
  await box(page).fill("/dat");
  await expect(
    page.getByRole("option", { name: /data-analysis/i }),
  ).toBeVisible();
  await box(page).press("Enter");
  await page.getByRole("textbox", { name: "Message" }).evaluate((element) => {
    const data = new DataTransfer();
    data.items.add(new File(["x"], "seeds.png", { type: "image/png" }));
    element.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: data,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  await expect.poll(() => saves).toContain("PUT files/0");
});

const row = (page: Page, need: string) =>
  card(page).getByRole("listitem").filter({ hasText: need });

for (const [need, name] of [
  ["A seed list", "seeds.txt"],
  ["A garden plan", "plan.txt"],
] as const)
  test(`the focus stays with the row after a file is added: ${need}`, async ({
    page,
  }) => {
    await arrange(page);
    await page.goto(path + "?welcome=1");
    const chooser = page.waitForEvent("filechooser");
    await add(page, need).focus();
    await page.keyboard.press("Enter");
    await (await chooser).setFiles(file(name));
    await expect(row(page, need)).toContainText(name);
    await expect(row(page, need)).toBeFocused();
  });

test("after Hide this the message box has the focus", async ({ page }) => {
  await arrange(page);
  await page.goto(path + "?welcome=1");
  await card(page).getByRole("button", { name: "Hide this" }).focus();
  await page.keyboard.press("Enter");
  await expect(card(page)).toHaveCount(0);
  await expect(box(page)).toBeFocused();
});

test("where the library can't be read the card stays and the row asks", async ({
  page,
}) => {
  await arrange(page, {
    job: { conversation: MOCK_THREAD_ID, given: { "1": "plan.txt" } },
  });
  await page.route("**/api/file-browser/v1/agents/*/folder**", (route) =>
    route.fulfill({ status: 503, json: { reason: "storage-busy" } }),
  );
  await page.goto(path);
  await expect(add(page, "A seed list")).toBeVisible();
  await expect(add(page, "A garden plan")).toBeVisible();
});

/** Saves a file under the name it came with, unless ``refusing`` is set. */
async function keepNames(page: Page) {
  const server = { refusing: false };
  await page.route(/\/files\/operations\?/, (route) => {
    if (server.refusing)
      return route.fulfill({
        status: 413,
        json: { reason: "file-too-large" },
      });
    const name = /filename="([^"]+)"/.exec(
      route.request().postDataBuffer()?.toString() ?? "",
    )![1]!;
    return route.fulfill({
      json: {
        path: `uploads/${name}`,
        sandbox_path: `/mnt/user-data/uploads/${name}`,
        size: 5,
        sha256: "f".repeat(64),
        deduplicated: false,
      },
    });
  });
  return server;
}

const takeOff = (page: Page) =>
  page
    .locator("form")
    .getByRole("button", { name: /^Remove/ })
    .first()
    .click();

/** Sends the message, and waits until it stands in the conversation. */
async function send(page: Page) {
  await box(page).fill("Here it is.");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(box(page)).toHaveValue("");
  await expect(card(page)).toContainText(
    "It has image.jpg for this conversation.",
  );
}

test("a refused file that was taken off is not noted when another of its name is sent", async ({
  page,
}) => {
  const { state, saves } = await arrange(page, {
    job: { needs: TWO, conversation: MOCK_THREAD_ID },
    messages: [{ type: "human", id: "q1", content: "What do I sow?" }],
  });
  const server = await keepNames(page);
  await page.goto(path);
  server.refusing = true;
  await choose(page, "A seed list", "image.jpg");
  await expect(
    page.getByRole("alert").filter({ hasText: "image.jpg" }),
  ).toBeVisible();
  await takeOff(page);
  server.refusing = false;
  await choose(page, "A price list", "image.jpg");
  await expect.poll(() => saves).toContain("PUT files/1");
  await send(page);
  expect(state.instance.job!.given).toEqual({ "1": "image.jpg" });
});

test("two rows given files of one name are both noted", async ({ page }) => {
  const { state } = await arrange(page, { job: { needs: TWO } });
  await keepNames(page);
  await page.goto(path + "?welcome=1");
  await choose(page, "A seed list", "image.jpg");
  await expect(add(page, "A seed list")).toHaveCount(0);
  await choose(page, "A price list", "image.jpg");
  await expect
    .poll(() => state.instance.job!.given)
    .toEqual({ "0": "image.jpg", "1": "image.jpg" });
});

for (const left of ["refused when the answer ends", "taken off"] as const)
  test(`a held file ${left} is not noted when another of its name is sent`, async ({
    page,
  }) => {
    const { state, saves, finish } = await answering(page, { needs: TWO });
    const server = await keepNames(page);
    await choose(page, "A seed list", "image.jpg");
    await expect(add(page, "A seed list")).toHaveCount(0);
    if (left === "taken off") {
      await takeOff(page);
      await finish();
    } else {
      server.refusing = true;
      await finish();
      await expect(
        page.getByRole("alert").filter({ hasText: "image.jpg" }),
      ).toBeVisible();
      await takeOff(page);
      server.refusing = false;
    }
    await choose(page, "A price list", "image.jpg");
    await expect.poll(() => saves).toContain("PUT files/1");
    await send(page);
    expect(state.instance.job!.given).toEqual({ "1": "image.jpg" });
  });
