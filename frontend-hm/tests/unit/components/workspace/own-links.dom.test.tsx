import { afterEach, beforeAll, beforeEach, expect, it, rs } from "@rstest/core";
import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useState } from "react";

let company = false;
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "ana",
      email: "ana@example.com",
      system_role: "user",
      oauth_provider: company ? "work" : null,
    },
    logout: rs.fn(),
  }),
}));

import { AccountSettingsPage } from "@/components/workspace/settings/account-settings-page";
import { UsedLinkNotice } from "@/components/workspace/used-link-notice";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { plain, wholeDay } from "@/core/i18n/unbroken";

type Answer = () => Promise<Response>;
const FEATURES = "/api/features";
const MINE = "/api/v1/auth/my-links";
const TOLD = "/api/v1/auth/my-links/told";
const ben = { kind: "person", name: "Ben Berg" };
const now = new Date(2026, 11, 23, 12);
const at = (month: number, day: number, hour: number, minute = 0) =>
  new Date(2026, month - 1, day, hour, minute).toISOString();
const link = (id: string, more = {}) => ({
  id,
  kind: "new",
  made_by: ben,
  made_at: at(12, 21, 9),
  state: "used",
  used_at: at(12, 21, 16, 20),
  notice: false,
  ...more,
});
const json =
  (body: unknown, status = 200): Answer =>
  async () =>
    Response.json(body, { status });
const listed = (...links: unknown[]) => json({ links });
const lost: Answer = () => Promise.reject(new TypeError("connection lost"));

let calls: { path: string; body?: unknown }[];
let answers: Record<string, Answer>;
let client: QueryClient;
const asked = (path: string) => calls.filter((call) => call.path === path);

beforeAll(async () => {
  // The part that is loaded late takes long the first time.
  await import("@/components/workspace/used-link-notice-block");
});
beforeEach(() => {
  rs.useFakeTimers({ now, toFake: ["Date"] });
  calls = [];
  answers = { [FEATURES]: json({ password_links: { news: true } }) };
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const path = new URL(
      input instanceof Request ? input.url : String(input),
      "http://localhost",
    ).pathname;
    calls.push({
      path,
      ...(init?.body ? { body: JSON.parse(init.body as string) } : {}),
    });
    const answer = answers[path];
    return answer ? answer() : json({}, 404)();
  });
});
afterEach(() => {
  cleanup();
  onlineManager.setOnline(true);
  company = false;
  rs.useRealTimers();
  rs.restoreAllMocks();
});

function show(page: React.ReactNode, zh = false) {
  client = new QueryClient({
    defaultOptions: { queries: { retryDelay: 1 } },
  });
  return render(
    <I18nContext.Provider
      value={{
        locale: zh ? "zh-CN" : "en-US",
        setLocale: () => undefined,
        t: zh ? zhCN : enUS,
      }}
    >
      <QueryClientProvider client={client}>
        <main id="workspace-content" tabIndex={-1}>
          {page}
        </main>
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
}
const settled = () =>
  act(() => new Promise<void>((resolve) => setTimeout(resolve, 60)));
const rows = async () =>
  within(await screen.findByRole("list")).getAllByRole("listitem");

// What the server says of the part, when it is not open to this person.
const closed = [
  {},
  { password_links: null },
  { password_links: false },
  { password_links: true },
];

const CANNOT =
  "From their own account, administrators can't open your private synths, or chats and files you haven't shared.";
/** What stands there for everybody, also where nobody has a password. */
const onlyCannot = () => {
  screen.getByRole("heading", { name: "What administrators can do" });
  screen.getByText(CANNOT);
  expect(screen.queryByText(/link/i)).toBeNull();
  expect(screen.queryByRole("list")).toBeNull();
};

it.each(closed)(
  "asks for no links, and only says what is private, while closed (%j)",
  async (features) => {
    answers = { [FEATURES]: json(features), [MINE]: listed(link("a")) };
    show(
      <>
        <UsedLinkNotice />
        <AccountSettingsPage />
      </>,
    );
    await settled();
    expect(asked(FEATURES)).toHaveLength(1);
    expect(calls.filter(({ path }) => path !== FEATURES)).toEqual([]);
    onlyCannot();
  },
);

it("asks nothing more when the settings are opened later", async () => {
  answers = { [FEATURES]: json({}) };
  function Later() {
    const [opened, setOpened] = useState(false);
    return (
      <>
        <UsedLinkNotice />
        <button onClick={() => setOpened(true)}>open</button>
        {opened && <AccountSettingsPage />}
      </>
    );
  }
  show(<Later />);
  await settled();
  fireEvent.click(screen.getByRole("button", { name: "open" }));
  await settled();
  expect(calls.map(({ path }) => path)).toEqual([FEATURES]);
});

it("lists each link with its maker and what became of it", async () => {
  answers[MINE] = listed(
    link("open", { made_at: at(12, 23, 9, 40), state: "open", used_at: null }),
    link("used", { made_at: at(12, 22, 15, 5), used_at: at(12, 23, 0, 5) }),
    link("over", {
      made_by: { kind: "gone", name: null },
      state: "over",
      used_at: null,
    }),
    link("operator", {
      kind: "reset",
      made_by: { kind: "provider", name: null },
      made_at: at(10, 2, 8),
      used_at: at(10, 3, 8),
    }),
  );
  show(<AccountSettingsPage />);
  expect(
    (await rows()).map((row) =>
      [...row.children].map((line) => plain(line.textContent)),
    ),
  ).toEqual([
    ["Made by Ben Berg, today at 9:40 AM.", "Not used yet."],
    ["Made by Ben Berg, yesterday at 3:05 PM.", "Used today at 12:05 AM."],
    ["Made by an administrator, December 21.", "Not used. It no longer works."],
    [
      "Made by the people who run HartMesh for your company, October 2.",
      "Used October 3.",
    ],
  ]);
  screen.getByRole("heading", { name: "What administrators can do" });
  screen.getByText(CANNOT);
  screen.getByText(
    "An administrator can make you a new link, for example when you forget your password. Whoever uses it gets in as you. Links made for you in the last 90 days are listed here.",
  );
});

it("lists them in Chinese", async () => {
  answers[MINE] = listed(
    link("a", { made_at: at(12, 23, 9, 40), used_at: at(12, 22, 15, 5) }),
    link("b", {
      made_by: { kind: "provider", name: null },
      state: "open",
      used_at: null,
    }),
    link("c", {
      made_by: { kind: "gone", name: null },
      state: "over",
      used_at: null,
    }),
  );
  show(<AccountSettingsPage />, true);
  expect((await rows()).map((row) => row.textContent)).toEqual([
    "由 Ben Berg 于今天 09:40 生成。已于昨天 15:05 使用。",
    wholeDay("由为你所在公司运行 HartMesh 的人员于 12月21日生成。尚未使用。"),
    wholeDay("由一位管理员于 12月21日生成。未使用，已失效。"),
  ]);
  cleanup();
  answers[MINE] = listed(link("d", { used_at: at(12, 20, 8) }));
  show(<AccountSettingsPage />, true);
  expect((await rows())[0]!.textContent).toBe(
    wholeDay("由 Ben Berg 于 12月21日生成。已于 12月20日使用。"),
  );
});

it("says in Chinese what administrators cannot open, and that the list is missing", async () => {
  answers[MINE] = json({}, 503);
  show(<AccountSettingsPage />, true);
  await screen.findByText("无法加载这些链接。");
  screen.getByText(
    "管理员使用自己的账号时，无法打开你的私有 Synth，也无法打开你未共享的对话和文件。",
  );
});

it("says that there is none", async () => {
  answers[MINE] = listed();
  show(<AccountSettingsPage />);
  await screen.findByText("No link was made for you in the last 90 days.");
  expect(screen.queryByRole("list")).toBeNull();
});

it("never takes a missing list for an empty one", async () => {
  answers[MINE] = json({ detail: { code: "busy", message: "INTERNAL" } }, 503);
  show(<AccountSettingsPage />);
  const again = await screen.findByRole("button", { name: "Try again" });
  screen.getByText("The links could not be loaded.");
  expect(screen.queryByText(/did not work/)).toBeNull();
  expect(screen.queryByText(/No link was made/)).toBeNull();
  expect(screen.queryByText(/INTERNAL/)).toBeNull();
  answers[MINE] = listed(link("a"));
  fireEvent.click(again);
  expect(await rows()).toHaveLength(1);
});

it.each([403, 404])(
  "leaves the links out when the server refuses them (%s)",
  async (status) => {
    answers[MINE] = json(
      { detail: { code: "sign_on_required", message: "INTERNAL" } },
      status,
    );
    show(<AccountSettingsPage />);
    await waitFor(() => expect(asked(MINE)).toHaveLength(1));
    await waitFor(onlyCannot);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  },
);

const both = [
  link("one", { notice: true }),
  link("seen"),
  link("two", {
    made_by: { kind: "provider", name: null },
    made_at: at(12, 1, 8),
    used_at: at(12, 2, 8, 5),
    notice: true,
  }),
];
const first =
  "Somebody chose a new password for your account on December 21 at 4:20 PM, with a link Ben Berg made on December 21.";
const second =
  "Somebody chose a new password for your account on December 2 at 8:05 AM, with a link the people who run HartMesh for your company made on December 1.";
const ok = () => screen.findByRole("button", { name: "OK" });

it("tells of used links and confirms exactly the ones that were shown", async () => {
  answers[MINE] = listed(...both);
  answers[TOLD] = listed(...both.map((one) => ({ ...one, notice: false })));
  show(<UsedLinkNotice />);
  const press = await ok();
  press.focus();
  screen.getByText(first);
  screen.getByText(second);
  screen.getByText(
    "If that was not you, tell an administrator, and ask for a new link.",
  );
  expect(asked(TOLD)).toEqual([]);
  fireEvent.click(press);
  await waitFor(() => expect(screen.queryByText(first)).toBeNull());
  expect(asked(TOLD)).toEqual([{ path: TOLD, body: { ids: ["one", "two"] } }]);
  expect(document.activeElement?.id).toBe("workspace-content");
});

it("tells it in Chinese", async () => {
  answers[MINE] = listed(...both);
  show(<UsedLinkNotice />, true);
  await screen.findByRole("button", { name: "知道了" });
  for (const told of [
    "有人于 12月21日 16:20 使用由 Ben Berg 于 12月21日生成的链接，为你的账号设置了新密码。",
    "有人于 12月2日 08:05 使用由为你所在公司运行 HartMesh 的人员于 12月1日生成的链接，为你的账号设置了新密码。",
  ])
    screen.getByText(wholeDay(told));
  screen.getByText("如果不是你本人操作，请告知管理员，并请其生成新链接。");
});

it("keeps telling when nobody answers, and goes when asked again", async () => {
  answers[MINE] = listed(...both);
  answers[TOLD] = lost;
  show(<UsedLinkNotice />);
  fireEvent.click(await ok());
  await screen.findByText("That did not work. Try again.");
  screen.getByText(first);
  answers[TOLD] = listed();
  fireEvent.click(await ok());
  await waitFor(() => expect(screen.queryByText(first)).toBeNull());
  expect(asked(TOLD).map(({ body }) => body)).toEqual([
    { ids: ["one", "two"] },
    { ids: ["one", "two"] },
  ]);
});

it("tells of one that was used in the meantime after the first is confirmed", async () => {
  answers[MINE] = listed(both[0]);
  answers[TOLD] = listed({ ...both[0], notice: false }, both[2]);
  show(<UsedLinkNotice />);
  fireEvent.click(await ok());
  await screen.findByText(second);
  expect(screen.queryByText(first)).toBeNull();
  answers[TOLD] = listed();
  fireEvent.click(await ok());
  await waitFor(() => expect(asked(TOLD)).toHaveLength(2));
  expect(asked(TOLD)[1]!.body).toEqual({ ids: ["two"] });
});

it("sends once, however often it is pressed", async () => {
  answers[MINE] = listed(both[0]);
  answers[TOLD] = () => new Promise(() => undefined);
  show(<UsedLinkNotice />);
  const press = await ok();
  fireEvent.click(press);
  fireEvent.click(press);
  await settled();
  expect(asked(TOLD)).toHaveLength(1);
});

it("leaves the focus with somebody who writes meanwhile", async () => {
  answers[MINE] = listed(both[0]);
  let answer = (_: Response) => undefined as void;
  answers[TOLD] = () => new Promise((resolve) => (answer = resolve));
  show(
    <>
      <UsedLinkNotice />
      <textarea aria-label="Message" />
    </>,
  );
  const press = await ok();
  press.focus();
  fireEvent.click(press);
  await waitFor(() => expect(asked(TOLD)).toHaveLength(1));
  screen.getByRole("textbox").focus();
  answer(await listed()());
  await waitFor(() => expect(screen.queryByText(first)).toBeNull());
  expect(document.activeElement).toBe(screen.getByRole("textbox"));
});

it("says at once that it did not work without a connection", async () => {
  answers[MINE] = listed(both[0]);
  answers[TOLD] = lost;
  show(<UsedLinkNotice />);
  const press = await ok();
  act(() => onlineManager.setOnline(false));
  fireEvent.click(press);
  await screen.findByText("That did not work. Try again.");
});

it.each([403, 404])(
  "goes when the server has no such list any more (%s)",
  async (status) => {
    answers[MINE] = listed(both[0]);
    answers[TOLD] = json({}, status);
    show(<UsedLinkNotice />);
    const press = await ok();
    answers[MINE] = json({}, status);
    fireEvent.click(press);
    await waitFor(() => expect(screen.queryByText(first)).toBeNull());
  },
);

it("shows what the list has now when the server refuses the answer", async () => {
  answers[MINE] = listed(both[0]);
  answers[TOLD] = json({}, 403);
  show(<UsedLinkNotice />);
  const press = await ok();
  answers[MINE] = listed(both[2]);
  fireEvent.click(press);
  await screen.findByText(second);
  expect(screen.queryByText(first)).toBeNull();
});

it("is not brought back by a list that was asked for before", async () => {
  answers[MINE] = listed(both[0]);
  answers[TOLD] = listed({ ...both[0], notice: false });
  show(<UsedLinkNotice />);
  const press = await ok();
  let answer = (_: Response) => undefined as void;
  answers[MINE] = () => new Promise((resolve) => (answer = resolve));
  void client.invalidateQueries({ queryKey: ["own-links"] });
  await waitFor(() => expect(asked(MINE)).toHaveLength(2));
  fireEvent.click(press);
  await waitFor(() => expect(screen.queryByText(first)).toBeNull());
  answer(await listed(both[0])());
  await settled();
  expect(screen.queryByText(first)).toBeNull();
});

it.each([
  [
    false,
    "Made by Ben Berg.Used.",
    "Somebody chose a new password for your account, with a link Ben Berg made.",
  ],
  [
    true,
    "由 Ben Berg 生成。已使用。",
    "有人使用由 Ben Berg 生成的链接，为你的账号设置了新密码。",
  ],
])("leaves out a time it cannot read (Chinese: %s)", async (zh, row, news) => {
  const strange = [
    link("a", { made_at: "soon", used_at: "", notice: true }),
    link("b", { made_at: undefined, used_at: null, notice: true }),
    link("c", { made_at: 7, used_at: {}, notice: true }),
  ];
  answers[MINE] = listed(...strange);
  show(
    <>
      <UsedLinkNotice />
      <AccountSettingsPage />
    </>,
    zh,
  );
  expect((await rows()).map((one) => one.textContent)).toEqual([row, row, row]);
  expect(await screen.findAllByText(news)).toHaveLength(3);
});

it("asks for no list while there is nothing to tell", async () => {
  answers[FEATURES] = json({ password_links: { news: false } });
  answers[MINE] = listed(...both);
  show(<UsedLinkNotice />);
  await settled();
  expect(asked(MINE)).toEqual([]);
});

it.each([
  [
    false,
    "Whoever manages your company's accounts can reset yours and get in as you. That does not show here.",
  ],
  [
    true,
    "管理公司账号的人可以重置你的账号并以你的身份登录。此类登录不会在此处显示。",
  ],
])(
  "tells company sign-in who else can get in, Chinese %s",
  async (zh, words) => {
    answers = { [FEATURES]: json({}) };
    const first = show(<AccountSettingsPage />, zh);
    await settled();
    expect(screen.queryByText(words)).toBeNull();
    first.unmount();
    company = true;
    show(<AccountSettingsPage />, zh);
    expect(await screen.findByText(words)).toBeTruthy();
    expect(asked(MINE)).toEqual([]);
  },
);
