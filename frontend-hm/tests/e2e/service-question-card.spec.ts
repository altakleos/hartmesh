import { expect, test, type Locator, type Page } from "@playwright/test";
import axe from "axe-core";

import type { Connections } from "../../src/core/connections/types";
import type { ServiceQuestionView } from "../../src/core/messages/service-question";
import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

import { atEverySize, sideways } from "./utils/low-rows";
import {
  handleRunStream,
  mockLangGraphAPI,
  MOCK_THREAD_ID,
} from "./utils/mock-api";

const messages = [
  {
    id: "ask",
    type: "human",
    content: "Reply to the supplier that Friday works.",
  },
  {
    id: "send",
    type: "ai",
    content: "",
    tool_calls: [{ id: "c1", name: "sample-mail_send_message", args: {} }],
  },
  {
    id: "service-question:q1",
    type: "tool",
    name: "sample-mail_send_message",
    tool_call_id: "c1",
    content: "For the model only.",
    artifact: {
      human_input: {
        source: "service_question",
        version: 1,
        kind: "human_input_request",
        request_id: "q1",
        tool_call_id: "c1",
        service_id: "sample-mail",
        vendor: "Sample Suite",
        scope: "personal",
        requester_id: "default",
        round: 1,
      },
    },
  },
];

const question: ServiceQuestionView = {
  request_id: "q1",
  state: "open",
  vendor: "Sample Suite",
  service_id: "sample-mail",
  scope: "personal",
  round: 1,
  administrator: false,
  outcome: null,
  title: "Send this reply?",
  message:
    "To: orders@supplier.example\n\nSubject: Delivery on Friday\n\nFriday works for us. Please deliver before noon.",
  choices: [
    { value: "ALLOW_THIS_TIME", label: "Allow this once", kind: "once" },
    {
      value: "ALWAYS_ALLOW_ACTION",
      label: "Always allow sending",
      kind: "always",
    },
    {
      value: "ALLOW_CONTACT_ALWAYS",
      label: "Always allow this recipient",
      kind: "always",
    },
    { value: "DENY_REQUEST", label: "Do not send", kind: "decline" },
  ],
  withheld: 0,
};

async function open(
  page: Page,
  { runs = [] as unknown[], chinese = false, two = false, refuse = false } = {},
) {
  if (chinese) {
    await page.context().addCookies([
      {
        name: "locale",
        value: "zh-CN",
        url: test.info().project.use.baseURL!,
      },
    ]);
  }
  mockLangGraphAPI(page, {
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Supplier", messages } as never,
    ],
    runStreamHandler: async (route) => {
      runs.push(route.request().postDataJSON());
      if (refuse)
        return route.fulfill({ status: 409, json: { detail: "refused" } });
      return handleRunStream(route);
    },
  });
  const view: Connections = {
    administrator: false,
    categories: sampleCategories,
    reason: null,
    sign_in: true,
    return_address: null,
    returned: null,
    services: [exampleService("sample-mail")],
  };
  await page.route(/\/api\/connections(?:\?|$)/, (route) =>
    route.fulfill({ json: view }),
  );
  await page.route("**/service-questions/q1", (route) =>
    route.fulfill({
      json: two
        ? {
            ...question,
            choices: question.choices?.filter((c) => c.kind !== "always"),
          }
        : question,
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const card = page.getByRole("region", {
    name: chinese ? "Sample Suite 请你先确认" : "Sample Suite asks you first",
  });
  await expect(card).toBeVisible({ timeout: 30000 });
  return card;
}

test("the asker reads the question, opens more choices by keyboard and answers @workspace-smoke", async ({
  page,
}) => {
  const runs: unknown[] = [];
  const card = await open(page, { runs });
  await expect(card).toContainText(
    "Sample Suite wrote what follows, and your answer goes to Sample Suite.",
  );
  await expect(card).toContainText("Friday works for us.");
  const more = card.getByRole("button", { name: "More choices" });
  await more.evaluate((button: HTMLElement) =>
    button.focus({ preventScroll: true }),
  );
  await page.keyboard.press("Enter");
  await expect(more).toHaveAttribute("aria-expanded", "true");
  await expect(more).toBeFocused();
  await expect(
    card.getByRole("button", { name: "Always allow sending" }),
  ).toBeVisible();

  await page.addScriptTag({ content: axe.source });
  const violations = await page.evaluate(async () => {
    const scanner = (window as unknown as { axe: typeof axe }).axe;
    const report = await scanner.run("section[data-service-question]");
    return report.violations.map((v) => v.id);
  });
  expect(violations).toEqual([]);

  await card
    .getByRole("button", { name: "Do not send" })
    .evaluate((button: HTMLElement) => button.focus({ preventScroll: true }));
  await page.keyboard.press("Enter");
  await expect.poll(() => runs.length).toBe(1);
  const body = JSON.stringify(runs[0]);
  expect(body).toContain('"option_id":"DENY_REQUEST"');
  expect(body).toContain('"hide_from_ui":true');
  expect(body).not.toContain("Do not send");
});

test("a refused choice stays available to the keyboard @workspace-smoke", async ({
  page,
}) => {
  const card = await open(page, { two: true, refuse: true });
  await expect(card.getByRole("button")).toHaveCount(2);
  const choice = card.getByRole("button", { name: "Do not send" });
  await choice.evaluate((button: HTMLElement) =>
    button.focus({ preventScroll: true }),
  );
  await page.keyboard.press("Enter");
  await expect(card.getByRole("alert")).toHaveText(
    "That did not work, and nothing was changed. Try again.",
  );
  await expect(choice).toBeEnabled();
  await expect(choice).toBeFocused();
});

test("after reload a reopened question reports the failure without resending @workspace-smoke", async ({
  page,
}) => {
  const runs: unknown[] = [];
  const card = await open(page, { runs });
  let sending = true;
  await page.route("**/service-questions/q1", (route) =>
    route.fulfill({
      json: sending ? { ...question, state: "sending" } : question,
    }),
  );
  await page.reload();
  const choice = card.getByRole("button", { name: "Do not send" });
  await expect(choice).toBeDisabled();
  sending = false;
  await expect(card.getByRole("alert")).toContainText("Try again.");
  await expect(choice).toBeEnabled();
  expect(runs).toHaveLength(0);
});

async function expectVisibleFocus(target: Locator) {
  await expect(target).toBeFocused();
  // Check a side of the outline inside the scroll pane. On a phone the
  // restored question can be taller than the available space.
  await expect
    .poll(() =>
      target.evaluate(async (element) => {
        const pane = element.closest(
          '[role="region"][tabindex="0"]',
        )!.parentElement!;
        let stable = 0;
        let previousTop = NaN;
        for (let frame = 0; frame < 60; frame++) {
          await new Promise(requestAnimationFrame);
          const box = element.getBoundingClientRect();
          stable = box.top === previousTop ? stable + 1 : 0;
          previousTop = box.top;
          if (stable < 15) continue;
          const style = getComputedStyle(element);
          const edge = box.left - parseFloat(style.outlineOffset) - 1;
          const port = pane.getBoundingClientRect();
          const top = Math.max(port.top, box.top, 0);
          const bottom = Math.min(port.bottom, box.bottom, innerHeight);
          return (
            element.matches(":focus-visible") &&
            style.outlineStyle !== "none" &&
            parseFloat(style.outlineWidth) > 0 &&
            edge >= Math.max(0, port.left) &&
            bottom - top >= 12 &&
            pane.contains(document.elementFromPoint(edge, (top + bottom) / 2))
          );
        }
        return false;
      }),
    )
    .toBe(true);
}

test("retrying a status read returns keyboard focus to the card @workspace-smoke", async ({
  page,
}) => {
  const runs: unknown[] = [];
  const card = await open(page, { runs });
  let offline = true;
  let sending = true;
  let release!: () => void;
  const hold = new Promise<void>((resolve) => (release = resolve));
  let retrying = false;
  await page.route("**/service-questions/q1", async (route) => {
    if (retrying) await hold;
    return offline
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({
          json: sending ? { ...question, state: "sending" } : question,
        });
  });
  await page.reload();
  const retry = page.getByRole("button", { name: "Try again", exact: true });
  await expect(retry).toBeVisible();
  await retry.evaluate((button: HTMLElement) =>
    button.focus({ preventScroll: true }),
  );
  retrying = true;
  await page.keyboard.press("Enter");
  await expect(retry).toBeDisabled();
  await expect(retry).toBeFocused();
  release();
  await expect(retry).toBeEnabled();
  await expect(retry).toBeFocused();
  offline = false;
  await page.keyboard.press("Enter");
  await expect(
    card.getByRole("button", { name: "Do not send" }),
  ).toBeDisabled();
  sending = false;
  await expect(card.getByRole("alert")).toBeVisible();
  await expectVisibleFocus(card);
  expect(runs).toHaveLength(0);
});

for (const response of ["waiting", "ended", 403, 404, "moved"] as const) {
  test(`focus after retrying a service read: ${response} @workspace-smoke`, async ({
    page,
  }) => {
    const runs: unknown[] = [];
    await open(page, { runs });
    const conversation = page.getByRole("region", { name: "Conversation" });
    let offline = true;
    let release!: () => void;
    const hold = new Promise<void>((resolve) => (release = resolve));
    let ended = response === "ended";
    await page.route("**/service-questions/q1", async (route) => {
      if (offline) return route.fulfill({ status: 503, json: {} });
      await hold;
      if (typeof response === "number") {
        return route.fulfill({ status: response, json: {} });
      }
      return route.fulfill({
        json: {
          state: ended ? "ended" : "waiting",
          vendor: question.vendor,
          waiting_for: "Ana",
        },
      });
    });
    await page.reload();
    const retry = page.getByRole("button", { name: "Try again", exact: true });
    await expect(retry).toBeVisible();
    await retry.evaluate((button: HTMLElement) =>
      button.focus({ preventScroll: true }),
    );
    offline = false;
    await page.keyboard.press("Enter");
    await expect(retry).toBeDisabled();
    if (response === "moved") {
      await conversation.evaluate((region: HTMLElement) =>
        region.focus({ preventScroll: true }),
      );
    }
    release();
    await expect(retry).toHaveCount(0);
    if (response === "waiting") {
      const waiting = page.getByText(/Waiting for Ana/);
      await expectVisibleFocus(waiting);
      ended = true;
      await expect(waiting).toHaveCount(0);
    }
    await expectVisibleFocus(conversation);
    expect(runs).toHaveLength(0);
  });
}

const chosen = (synth: string | null) => ({
  synth,
  choice: { en: "Limited", zh: "受限" },
});
const HELD_BACK = "held_back" as const;
const UNKNOWN = "unknown" as const;
const UNSURE = [
  "It isn't known whether your answer reached Sample Mail. Check there before you try again.",
  "尚不清楚你的回答是否已送达 Sample Mail。请先在该服务中确认，再重试。",
];
const endings: [Partial<ServiceQuestionView>, string[]][] = [
  [
    { state: HELD_BACK, held_back: chosen("Garden help") },
    [
      "Your Sample Mail was not used for one step: it was set to “Limited” for Garden help.",
      "有一个步骤没有使用你的 Sample Mail：当时你为 Garden help 设置的是“受限”。",
    ],
  ],
  [
    { state: HELD_BACK, scope: "company", held_back: chosen(null) },
    [
      "The company's Sample Mail was not used for one step: it was set to “Limited”.",
      "有一个步骤没有使用公司的 Sample Mail：当时它设置为“受限”。",
    ],
  ],
  [
    { state: HELD_BACK, scope: "company", held_back: chosen("Garden help") },
    [
      "The company's Sample Mail was not used for one step: it was set to “Limited” for Garden help.",
      "有一个步骤没有使用公司的 Sample Mail：当时它为 Garden help 设置的是“受限”。",
    ],
  ],
  [{ state: UNKNOWN, held_back: chosen("Garden help") }, UNSURE],
  [{ state: UNKNOWN, scope: "company" }, UNSURE],
];
for (const chinese of [false, true])
  test(`a card that a choice ended, or nobody knows how, says so at every size, ${chinese ? "Chinese" : "English"} @phone @workspace-smoke`, async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const card = await open(page, { chinese });
    await page.route("**/api/features", (route) =>
      route.fulfill({
        json: {
          agent_instances: { enabled: true, execution: "ready", reason: null },
          synth_start: true,
        },
      }),
    );
    const answer = async (view: Partial<ServiceQuestionView>) => {
      await page.unroute("**/service-questions/q1");
      await page.route("**/service-questions/q1", (route) =>
        route.fulfill({ json: view }),
      );
      await page.reload();
      await expect(card).toBeVisible({ timeout: 30_000 });
    };
    const at = chinese ? 1 : 0;
    for (const [view, lines] of endings) {
      await answer({
        request_id: "q1",
        vendor: "Sample Suite",
        service_id: "sample-mail",
        scope: "personal",
        ...view,
      });
      await expect(card).toContainText(lines[at]!);
      await expect(card.getByRole("button")).toHaveCount(0);
      await atEverySize(page, async () => {
        expect(await sideways(card)).toBeLessThanOrEqual(1);
      });
    }
    // The question stands there again: it can be answered, and nothing claims that it was not.
    await answer({ ...question, answer_lost: true });
    await expect(card.getByRole("alert")).toHaveText(UNSURE[at]!);
    await expect(
      card.getByRole("button", { name: "Do not send" }),
    ).toBeEnabled();
    await atEverySize(page, async () => {
      expect(await sideways(card)).toBeLessThanOrEqual(1);
    });
  });

for (const width of [320, 360, 640, 768, 1280]) {
  for (const chinese of [false, true]) {
    test(`the ${chinese ? "Chinese" : "English"} card fits at ${width} px with text at 200 %`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 640 ? 400 : 800 });
      const card = await open(page, { chinese });
      await page.addStyleTag({
        content: "html { font-size: 200% !important; }",
      });
      const more = card.getByRole("button", {
        name: chinese ? "更多选项" : "More choices",
      });
      await more.evaluate((button: HTMLElement) =>
        button.focus({ preventScroll: true }),
      );
      await page.keyboard.press("Enter");
      await expect(more).toBeFocused();
      for (const choice of question.choices!) {
        await expect(
          card.getByRole("button", { name: choice.label }),
        ).toBeVisible();
      }
      const overflow = await card.evaluate((element) => {
        const box = element.getBoundingClientRect();
        return [...element.querySelectorAll("*")]
          .filter((child) => {
            const inner = child.getBoundingClientRect();
            return (
              inner.width > 0 &&
              (inner.right > box.right + 1 || inner.left < box.left - 1)
            );
          })
          .map((child) => child.tagName + "." + child.className);
      });
      expect(overflow).toEqual([]);
      const targets = await card.getByRole("button").evaluateAll((buttons) => {
        const size = matchMedia("(pointer: coarse)").matches ? 44 : 36;
        return buttons.every((button) => {
          const { width, height } = button.getBoundingClientRect();
          return width >= size && height >= size;
        });
      });
      expect(targets).toBe(true);
    });
  }
}
