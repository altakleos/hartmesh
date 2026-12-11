import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  handleRunStream,
  MOCK_THREAD_ID,
  mockLangGraphAPI,
} from "./utils/mock-api";
const title = "Workshop delivery";
const path = `/workspace/chats/${MOCK_THREAD_ID}`;
const server = "Synthetic backend failure";
const question = {
  type: "human",
  id: "question",
  content: "Make a schedule for the delivery.",
};
const answer = {
  type: "ai",
  id: "answer",
  content: "The delivery can come on Thursday.",
};
const fields = [
  { name: "receipt", label: "Include receipt", type: "checkbox" },
  { name: "note", label: "Handoff note", type: "textarea" },
];
const form = [
  question,
  {
    type: "ai",
    id: "ask",
    content: "",
    tool_calls: [{ name: "ask_clarification", id: "clarify", args: {} }],
  },
  {
    type: "tool",
    id: "form",
    name: "ask_clarification",
    tool_call_id: "clarify",
    content: "Confirm the handoff.",
    artifact: {
      human_input: {
        version: 2,
        kind: "human_input_request",
        source: "ask_clarification",
        request_id: "clarification:clarify",
        input_mode: "form",
        question: "Confirm the handoff.",
        fields,
      },
    },
  },
];
async function setup(page: Page, messages: unknown[], initiallyPinned = false) {
  const metadata = { deerflow_pinned: initiallyPinned };
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title,
        messages,
        metadata,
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
            metadata,
            values: { title },
            status: "idle",
          },
        })
      : route.fallback(),
  );
  return metadata;
}

const notice = "[data-sonner-toast]";
const ordinaryAnswer = answer.content;

test.beforeEach(async ({ page }, info) => {
  await page.setViewportSize(
    info.project.name === "webkit-phone"
      ? { width: 375, height: 667 }
      : info.project.name === "chromium-phone"
        ? { width: 360, height: 640 }
        : { width: 1280, height: 800 },
  );
});

async function centerOf(button: Locator) {
  await button.scrollIntoViewIfNeeded();
  const box = await button.boundingBox();
  if (!box) throw new Error("Expected a visible control to press");
  return {
    x: Math.floor(box.x + box.width / 2),
    y: Math.floor(box.y + box.height / 2),
  };
}

function coversPoint(button: Locator, point: { x: number; y: number }) {
  return button.evaluate(
    (element, { x, y }) => element.contains(document.elementFromPoint(x, y)),
    point,
  );
}

for (const initiallyPinned of [false, true]) {
  test(
    `a failed ${initiallyPinned ? "unpin" : "pin"} keeps its row and announces the error`,
    { tag: "@phone" },
    async ({ page }, info) => {
      const metadata = await setup(page, [question, answer], initiallyPinned);
      let succeed = false;
      let requested = initiallyPinned;
      await page.route(`**/api/threads/${MOCK_THREAD_ID}`, (route) => {
        if (route.request().method() !== "PATCH") return route.fallback();
        requested = route.request().postDataJSON().metadata.deerflow_pinned;
        if (!succeed)
          return route.fulfill({ status: 409, json: { detail: server } });
        metadata.deerflow_pinned = requested;
        return route.fulfill({ json: { thread_id: MOCK_THREAD_ID, metadata } });
      });
      await page.goto(path);
      await expect(
        page.getByText(ordinaryAnswer, { exact: true }),
      ).toBeVisible();
      await page
        .getByRole("button", { name: "More for this conversation" })
        .click();
      const menu = page.getByRole("dialog", {
        name: title,
        exact: true,
      });
      const initial = menu.getByRole("button", {
        name: initiallyPinned ? "Unpin chat" : "Pin chat",
        exact: true,
      });
      const point = await centerOf(initial);
      const press = () =>
        info.project.name.endsWith("-phone")
          ? page.touchscreen.tap(point.x, point.y)
          : page.mouse.click(point.x, point.y);
      expect(await coversPoint(initial, point)).toBe(true);
      await press();
      const message = menu.getByRole("alert");
      await expect(message).toHaveText(
        initiallyPinned
          ? "This chat could not be unpinned. Try again."
          : "This chat could not be pinned. Try again.",
      );
      await expect(initial).toBeVisible();
      expect(
        await coversPoint(initial, point),
        "The original tap still hits the pin row",
      ).toBe(true);
      expect(requested).toBe(!initiallyPinned);
      await expect(page.getByText(server, { exact: true })).toHaveCount(0);
      await expect(page.locator(notice)).toHaveCount(0);
      succeed = true;
      await press();
      await expect(
        menu.getByRole("button", {
          name: initiallyPinned ? "Pin chat" : "Unpin chat",
          exact: true,
        }),
      ).toBeVisible();
      await expect(message).toHaveCount(0);
    },
  );
}

test(
  "an answer failure stays next to the choices and preserves the form",
  { tag: "@phone" },
  async ({ page }, info) => {
    await setup(page, form);
    let sends = 0;
    let submitted: unknown;
    await page.route("**/api/langgraph/**/runs/stream", (route) => {
      sends += 1;
      const input = route.request().postDataJSON().input;
      if (sends === 1) {
        submitted = input;
        return route.fulfill({ status: 409, json: { detail: server } });
      }
      expect(input).toEqual(submitted);
      return handleRunStream(route, {}, [...form, ...input.messages]);
    });
    await page.goto(path);
    const card = page.getByTestId("human-input-card");
    const checkbox = card.getByRole("checkbox", { name: "Include receipt" });
    const notes = card.getByRole("textbox", { name: "Handoff note" });
    const submit = card.getByRole("button", { name: "Submit", exact: true });
    await checkbox.check();
    await notes.fill("Leave it at the side door.");
    // Let Playwright wait for the button to settle before the first press.
    // Replay its actual coordinates after the refusal.
    await submit.evaluate((button) => {
      button.addEventListener(
        "pointerdown",
        (event) => {
          const { clientX, clientY } = event as PointerEvent;
          button.setAttribute("data-pressed-x", String(clientX));
          button.setAttribute("data-pressed-y", String(clientY));
        },
        { once: true },
      );
    });
    const phone = info.project.name.endsWith("-phone");
    if (phone) await submit.tap();
    else await submit.click();
    const x = await submit.getAttribute("data-pressed-x");
    const y = await submit.getAttribute("data-pressed-y");
    expect(x).not.toBeNull();
    expect(y).not.toBeNull();
    const point = { x: Number(x), y: Number(y) };
    const press = () =>
      phone
        ? page.touchscreen.tap(point.x, point.y)
        : page.mouse.click(point.x, point.y);
    const failure = card.getByRole("alert");
    await expect(failure).toHaveText("Your answer was not sent. Try again.");
    expect(
      await coversPoint(submit, point),
      "The original tap still hits Submit",
    ).toBe(true);
    await expect(checkbox).toBeChecked();
    await expect(notes).toHaveValue("Leave it at the side door.");
    await expect(page.locator(notice)).toHaveCount(0);
    await expect(page.getByText(server, { exact: false })).toHaveCount(0);
    expect(sends).toBe(1);
    await press();
    await expect(failure).toHaveCount(0);
    expect(sends).toBe(2);
  },
);

test("an earlier page can be retried without hiding the open conversation", async ({
  page,
}) => {
  await setup(page, [question, answer]);
  const earlier = {
    type: "human",
    id: "earlier",
    content: "Please check the delivery date.",
  };
  let succeed = false;
  await page.route(
    `**/api/threads/${MOCK_THREAD_ID}/messages/page**`,
    (route) => {
      const before = new URL(route.request().url()).searchParams.has(
        "before_seq",
      );
      if (before && !succeed) {
        return route.fulfill({ status: 500, json: { detail: server } });
      }
      return route.fulfill({
        json: {
          has_more: !before,
          next_before_seq: before ? null : 2,
          data: (before ? [earlier] : [question, answer]).map(
            (content, index) => ({
              content,
              seq: before ? 1 : index + 2,
              created_at: "2026-12-01T12:00:00Z",
              metadata: {},
              run_id: "delivery-run",
            }),
          ),
        },
      });
    },
  );
  await page.goto(path);
  const savedReply = page.getByText(ordinaryAnswer, { exact: true });
  await expect(savedReply).toBeVisible();
  const failure = page.getByText("Earlier messages could not be loaded.");
  await expect(failure).toBeVisible();
  await expect(savedReply).toBeVisible();
  await expect(page.getByText(server, { exact: true })).toHaveCount(0);
  await expect(page.locator(notice)).toHaveCount(0);
  succeed = true;
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(page.getByText(earlier.content, { exact: true })).toBeVisible();
  await expect(savedReply).toBeVisible();
  await expect(failure).toHaveCount(0);
});

test(
  "an open conversation keeps its messages while the server is away",
  { tag: "@phone" },
  async ({ page }) => {
    await setup(page, [question, answer]);
    let offline = false;
    let accountChecks = 0;
    await page.route("**/api/v1/auth/me", (route) => {
      if (!offline) return route.fallback();
      accountChecks++;
      return route.abort("connectionreset");
    });
    await page.goto(path);
    const savedReply = page.getByText(ordinaryAnswer, { exact: true });
    await expect(savedReply).toBeVisible();
    await page.clock.install();
    await page.clock.fastForward(12_000);
    offline = true;
    await page.evaluate(() => window.dispatchEvent(new Event("offline")));
    await expect.poll(() => accountChecks).toBeGreaterThan(0);
    await page.clock.fastForward(3000);
    await expect(page.getByText(/cannot reach its server/)).toBeVisible();
    await page.clock.fastForward(30_000);
    await expect(savedReply).toBeVisible();
    await expect(page.locator(notice)).toHaveCount(0);
    await expect(page.getByText(/Failed to load thread history/)).toHaveCount(
      0,
    );
  },
);
