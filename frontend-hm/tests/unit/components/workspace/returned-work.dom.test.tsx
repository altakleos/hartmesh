import { afterEach, beforeAll, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "blake", system_role: "user" } }),
}));

import { ReturnedWork } from "@/components/workspace/returned-work";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

let flag: unknown;
let returned: unknown;
let after: () => Promise<Response>;
let asked: number;
let sent: unknown[];
let ids = 0;
let id: string;

// The part that is loaded late takes long the first time.
beforeAll(async () => {
  await import("@/components/workspace/returned-work-notice");
});
beforeEach(() => {
  flag = true;
  asked = 0;
  sent = [];
  // Each account that is turned on again has an id of its own.
  id = `back-${++ids}`;
  after = () => Promise.resolve(Response.json({ returned: null }));
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = input instanceof Request ? input.url : input.toString();
    if (url.includes("/api/features"))
      return Promise.resolve(Response.json({ returned_work: flag }));
    if (init?.method === "POST") {
      sent.push(JSON.parse(init.body as string));
      return after();
    }
    asked += 1;
    return Promise.resolve(Response.json({ returned }));
  });
});
afterEach(() => {
  cleanup();
  rs.useRealTimers();
  rs.restoreAllMocks();
});

const show = (zh = false, next?: ReactNode) =>
  render(
    <I18nContext.Provider
      value={{
        locale: zh ? "zh-CN" : "en-US",
        setLocale: () => undefined,
        t: zh ? zhCN : enUS,
      }}
    >
      <QueryClientProvider client={new QueryClient()}>
        <main id="workspace-content" tabIndex={-1}>
          <ReturnedWork>{next}</ReturnedWork>
          <p>Page</p>
        </main>
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
const pause = (ms: number) =>
  act(() => new Promise((resolve) => setTimeout(resolve, ms)));

it.each([undefined, false, "yes"])(
  "asks nothing without the server's word: %j",
  async (value) => {
    flag = value;
    show();
    await pause(50);
    expect(asked).toBe(0);
    expect(document.body.textContent).toBe("Page");
  },
);

it.each([
  [2, ["telegram"], 3, "2 schedules, Telegram, 3 connections"],
  [1, [], 1, "1 schedule, 1 connection"],
  [0, ["slack", "later-app"], 0, "Slack"],
])(
  "names what works again: %j %j %j",
  async (schedules, apps, connections, list) => {
    returned = { id, schedules, apps, connections };
    show();
    expect((await screen.findByRole("status")).textContent).toBe(
      `Your account is on again.These work again: ${list}.OK`,
    );
  },
);

it("says it in Chinese", async () => {
  returned = { id, schedules: 2, apps: ["telegram"], connections: 1 };
  show(true);
  expect((await screen.findByRole("status")).textContent).toBe(
    "你的账号已重新启用。以下内容已恢复：2 个定时任务、Telegram、1 个连接。知道了",
  );
});

it.each([
  ["nothing", null],
  [
    "what it cannot name",
    { schedules: 0, apps: ["later-app"], connections: 0 },
  ],
  ["numbers that are none", { schedules: "2", apps: null, connections: -1 }],
])("shows nothing for %s", async (_, answer) => {
  returned = answer && { id, ...answer };
  show();
  await waitFor(() => expect(asked).toBe(1));
  await pause(30);
  expect(document.body.textContent).toBe("Page");
});

it("goes with OK, keeps the focus on the page and does not return", async () => {
  returned = { id, schedules: 2, apps: [], connections: 0 };
  show();
  fireEvent.click(await screen.findByRole("button", { name: "OK" }));
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  expect(document.activeElement?.id).toBe("workspace-content");
  await waitFor(() => expect(sent).toEqual([{ id }]));
  cleanup();
  show();
  await waitFor(() => expect(asked).toBe(2));
  await pause(30);
  expect(screen.queryByRole("status")).toBeNull();
});

it("shows the newer one that comes back for the answer", async () => {
  returned = { id, schedules: 2, apps: [], connections: 0 };
  after = () =>
    Promise.resolve(
      Response.json({
        returned: { id: `${id}-later`, schedules: 5, apps: [], connections: 0 },
      }),
    );
  show();
  fireEvent.click(await screen.findByRole("button", { name: "OK" }));
  expect((await screen.findByRole("status")).textContent).toContain(
    "5 schedules",
  );
});

it("sends a lost OK twice more, then leaves it in silence", async () => {
  returned = { id, schedules: 2, apps: [], connections: 0 };
  after = () => Promise.reject(new TypeError("Failed to fetch"));
  show();
  const ok = await screen.findByRole("button", { name: "OK" });
  rs.useFakeTimers();
  fireEvent.click(ok);
  await act(() => rs.advanceTimersByTimeAsync(5_500));
  expect(sent).toHaveLength(3);
  await act(() => rs.advanceTimersByTimeAsync(60_000));
  expect(sent).toHaveLength(3);
  expect(document.body.textContent).toBe("Page");
});

const next = <button type="button">Next</button>;
const nextButton = () => screen.queryByRole("button", { name: "Next" });

it("holds the next notice back until OK, and leaves it alone from then on", async () => {
  returned = { id, schedules: 2, apps: [], connections: 0 };
  let answer: (response: Response) => void = () => undefined;
  after = () => new Promise((resolve) => (answer = resolve));
  show(false, next);
  await screen.findByRole("status");
  expect(nextButton()).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "OK" }));
  await waitFor(() => expect(nextButton()).not.toBeNull());
  expect(document.activeElement?.id).toBe("workspace-content");
  // The server's word that all is read must not take the focus from it.
  const first = nextButton()!;
  first.focus();
  flag = false;
  await act(async () => answer(Response.json({ returned: null })));
  await pause(50);
  expect(nextButton()).toBe(first);
  expect(document.activeElement).toBe(first);
});

it.each([
  ["is not flagged", false, null],
  ["has nothing to say", true, null],
])("lets the next notice through when it %s", async (_, value, answer) => {
  flag = value;
  returned = answer;
  show(false, next);
  await waitFor(() => expect(nextButton()).not.toBeNull());
});
