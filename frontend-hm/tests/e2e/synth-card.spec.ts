import { expect, test, type Page } from "@playwright/test";

import {
  agent,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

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
  { start = true, job = {} as Partial<Job>, claim = Promise.resolve() } = {},
) {
  const state = await setupAgents(page, {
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

test("in Chinese @phone", async ({ page }) => {
  await arrange(page);
  await page
    .context()
    .addCookies([
      { name: "locale", value: "zh-CN", url: "http://localhost:3000" },
    ]);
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
