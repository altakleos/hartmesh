import { expect, test, type Page, type Route } from "@playwright/test";

import { synthDetail, SYNTH_ID } from "../fixtures/synth";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const chat = `/workspace/chats/${MOCK_THREAD_ID}`;
const RUN = "00000000-0000-0000-0000-000000000081";
const NEXT_RUN = "00000000-0000-0000-0000-000000000082";
const partial = "Two shelves require new stock.";

/**
 * Opens a chat with an answer under way that this page did not start. The
 * page joins its stream, and the server never answers that request.
 */
async function openRunningChat(
  page: Page,
  {
    synth = false,
    holdStatus = false,
    failStop,
    waiting = false,
    join,
    beforeCancel,
  }: {
    synth?: boolean;
    holdStatus?: boolean;
    failStop?: "refused" | "lost";
    waiting?: boolean;
    join?: (route: Route) => Promise<void>;
    beforeCancel?: () => Promise<void>;
  } = {},
) {
  const resident = synthDetail({ owner_id: "default", name: "Analyst" });
  const seen: string[] = [];
  const joins: string[] = [];
  let stopped = false;
  let statusAsked = false;
  const active = () => (!stopped ? RUN : waiting ? NEXT_RUN : null);
  const run = (id: string) => ({
    run_id: id,
    thread_id: MOCK_THREAD_ID,
    assistant_id: "lead_agent",
    status: id === active() ? "running" : "interrupted",
    metadata: {},
    kwargs: {},
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  });
  mockLangGraphAPI(page, {
    features: { runInputs: true, agentInstancesEnabled: synth },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Stock count",
        agent_instance: synth
          ? {
              id: SYNTH_ID,
              name: resident.name,
              status: "active",
              requester_id: "default",
            }
          : null,
        messages: [
          { type: "human", id: "question", content: "Check the shelves." },
          { type: "ai", id: "answer", content: partial, run_id: RUN },
        ],
      },
    ],
  });
  if (synth) {
    await page.route(`**/api/agent-instances/${SYNTH_ID}`, (route) =>
      route.fulfill({ json: resident }),
    );
    await page.route(
      `**/api/agent-instances/${SYNTH_ID}/conversations/${MOCK_THREAD_ID}/participants`,
      (route) =>
        route.fulfill({
          json: { kind: "chat", participants: [], requester_id: "default" },
        }),
    );
  }
  await page.route(`**/api/threads/${MOCK_THREAD_ID}/inputs`, (route) =>
    route.fulfill({
      json: {
        items: waiting
          ? [
              {
                id: "waiting-message",
                target_run_id: RUN,
                message_id: "waiting-human",
                text: "Then count the boxes.",
                mode: "queue",
                status: stopped ? "applied" : "pending",
                created_at: "2026-01-01T00:00:01Z",
                ...(stopped ? { run_id: NEXT_RUN } : {}),
              },
            ]
          : [],
        active_run_id: active(),
      },
    }),
  );
  const runs = `**/api/langgraph/threads/${MOCK_THREAD_ID}/runs`;
  await page.route(`${runs}?*`, (route) =>
    route.fulfill({ json: [run(RUN), ...(active() ? [run(active()!)] : [])] }),
  );
  await page.route(new RegExp(`/runs/(${RUN}|${NEXT_RUN})$`), (route) => {
    statusAsked = true;
    if (holdStatus) return;
    return route.fulfill({
      json: run(new URL(route.request().url()).pathname.split("/").at(-1)!),
    });
  });
  await page.route(`${runs}/*/stream?*`, (route) => {
    joins.push(new URL(route.request().url()).pathname.split("/").at(-2)!);
    seen.push("stream asked");
    return join?.(route);
  });
  page.on("requestfailed", (request) => {
    if (request.url().includes(`/runs/${RUN}/stream?`))
      seen.push("stream dropped");
  });
  await page.route(`${runs}/*/cancel?*`, async (route) => {
    if (failStop === "lost") return route.abort("connectionreset");
    if (failStop === "refused")
      return route.fulfill({
        status: 409,
        json: { detail: "The run is active on another worker" },
      });
    await beforeCancel?.();
    stopped = true;
    seen.push("cancel answered");
    await route.fulfill({ status: 204 });
  });
  await page.goto(chat);
  await expect(page.getByText(partial, { exact: true })).toBeVisible();
  if (holdStatus) await expect.poll(() => statusAsked).toBe(true);
  else await expect.poll(() => joins).toContain(RUN);
  return {
    joins,
    seen,
    stop: page.getByRole("button", { name: "Stop current work", exact: true }),
    send: page.getByRole("button", { name: "Send", exact: true }),
    box: page.getByRole("textbox", { name: "Message", exact: true }),
    notice: page
      .getByRole("status")
      .filter({ hasText: "You stopped this reply." }),
  };
}

for (const synth of [false, true]) {
  test(`@phone Stop while the page joins an answer opens Send at once in ${synth ? "a chat with a synth" : "an ordinary chat"}`, async ({
    page,
  }) => {
    const { box, joins, notice, seen, send, stop } = await openRunningChat(
      page,
      { synth },
    );
    await stop.click();
    await expect(notice).toBeVisible();
    await box.fill("Record the delivery");
    await expect(send).toBeEnabled({ timeout: 3000 });
    await expect(stop).toHaveCount(0);
    await expect
      .poll(() => seen)
      .toEqual(["stream asked", "cancel answered", "stream dropped"]);
    // A new visit has nothing to join and can send as well.
    await page.reload();
    await expect(page.getByText(partial, { exact: true })).toBeVisible();
    await box.fill("Record the delivery");
    await expect(send).toBeEnabled({ timeout: 3000 });
    expect(joins).toEqual([RUN]);
  });
}

for (const failure of ["refused", "lost"] as const) {
  test(`@phone Stop between two tries to join a ${failure} stream opens Send without an error`, async ({
    page,
  }) => {
    let tries = 0;
    let askCancel!: () => void;
    const cancelAsked = new Promise<void>((resolve) => {
      askCancel = resolve;
    });
    let lose!: () => void;
    const lastLost = new Promise<void>((resolve) => {
      lose = resolve;
    });
    const { box, notice, send, stop } = await openRunningChat(page, {
      join: async (route) => {
        tries += 1;
        // Stop lands in the wait after the third try, the page's longest.
        if (tries === 3) await cancelAsked;
        if (failure === "refused") await route.fulfill({ status: 503 });
        else await route.abort("connectionreset");
        if (tries === 3) lose();
      },
      beforeCancel: async () => {
        askCancel();
        await lastLost;
      },
    });
    await stop.click();
    await expect(notice).toBeVisible({ timeout: 10_000 });
    await box.fill("Record the delivery");
    await expect(send).toBeEnabled({ timeout: 1000 });
    // An error would follow when the wait is over.
    await page.waitForTimeout(1000);
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);
    expect(tries).toBe(3);
  });
}

test("Stop before the page asks for the stream opens Send at once", async ({
  page,
}) => {
  const { box, joins, notice, send, stop } = await openRunningChat(page, {
    holdStatus: true,
  });
  await stop.click();
  await expect(notice).toBeVisible();
  await box.fill("Record the delivery");
  await expect(send).toBeEnabled({ timeout: 3000 });
  expect(joins).toEqual([]);
});

for (const failure of ["refused", "lost"] as const) {
  test(`a ${failure} Stop while the page joins does not say that the answer ended`, async ({
    page,
  }) => {
    const { joins, notice, seen, stop } = await openRunningChat(page, {
      failStop: failure,
    });
    await stop.click();
    await expect(
      page.getByText(
        failure === "refused"
          ? /The run is active on another worker/
          : /Unable to connect/,
      ),
    ).toBeVisible();
    await expect(stop).toBeEnabled();
    await expect(notice).toHaveCount(0);
    expect(seen).toEqual(["stream asked"]);
    expect(joins).toEqual([RUN]);
  });
}

test("Stop while the page joins goes on to the message that waits in line", async ({
  page,
}) => {
  const { joins, notice, stop } = await openRunningChat(page, {
    waiting: true,
  });
  await stop.click();
  await expect(notice).toBeVisible();
  await expect.poll(() => joins, { timeout: 5000 }).toEqual([RUN, NEXT_RUN]);
  await expect(stop).toBeEnabled();
});

for (const synth of [false, true]) {
  test(`@phone keyboard Stop keeps the focus while the server answers in ${synth ? "a chat with a synth" : "an ordinary chat"}`, async ({
    page,
  }) => {
    let answer!: () => void;
    const answered = new Promise<void>((resolve) => {
      answer = resolve;
    });
    const { box, notice, stop } = await openRunningChat(page, {
      synth,
      beforeCancel: () => answered,
    });
    await stop.focus();
    await page.keyboard.press("Enter");
    // While the request is out, focus is not dropped onto the page.
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(resolve)),
    );
    expect(
      await page.evaluate(() => document.activeElement === document.body),
    ).toBe(false);
    answer();
    await expect(notice).toBeVisible();
    await expect(box).toBeFocused();
  });
}
