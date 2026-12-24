import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useEffect, useState } from "react";

let me = { id: "iris.vale", email: "iris@example.com", system_role: "admin" };
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: me, refreshUser: () => Promise.resolve() }),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
}));

import { PeoplePage } from "@/components/workspace/settings/people/people-page";
import {
  backFromChatApp,
  onSettingsPopState,
  openChatApp,
  openSettingsDialog,
  syncSettingsLocation,
  useSettingsDialog,
} from "@/components/workspace/settings/settings-dialog-store";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import { plain } from "@/core/i18n/unbroken";
import type { Account, Accounts } from "@/core/people/accounts";

import {
  account,
  accounts,
  fromOlderGateway,
  linked,
  reader,
  turnedOff,
} from "../../../../../fixtures/accounts";

const KEY = "synthetic-key-0001";
const LINK = `${window.location.origin}/start#${KEY}`;
const DAY = "2026-12-29";
let view: Accounts;
let done: boolean;
let posts: { path: string; body: Record<string, unknown> }[];
let answer: () => Promise<Response>;
let client: QueryClient;

const answers =
  (body: unknown, status = 200) =>
  () =>
    Promise.resolve(Response.json(body, { status }));
const refuses = (status: number, code: string) =>
  answers({ detail: { code, message: "x" } }, status);
const made = (another = false) =>
  answers({ key: KEY, last_day: DAY, instead_of_another: another });
const added = answers(
  { id: "casey", address: "casey@example.com", key: KEY, last_day: DAY },
  201,
);

beforeEach(() => {
  me = { ...me, id: "iris.vale" };
  posts = [];
  done = false;
  rs.useFakeTimers({
    now: new Date("2026-12-22T12:00:00Z"),
    toFake: ["Date"],
  });
  rs.spyOn(window, "matchMedia").mockImplementation(
    () =>
      ({
        matches: false,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }) as unknown as MediaQueryList,
  );
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = input instanceof Request ? input.url : input.toString();
    if (url.includes("/api/features"))
      return Promise.resolve(
        Response.json({
          branding: {
            provider: {
              display_name: "Acme",
              support_url: "https://support.example.com/help",
            },
          },
        }),
      );
    if (init?.method === "POST") {
      posts.push({
        path: new URL(url, window.location.href).pathname,
        body: JSON.parse(init.body as string) as Record<string, unknown>,
      });
      return answer();
    }
    return Promise.resolve(
      Response.json({
        ...view,
        act: { act_id: "x", act: null, done, at: null },
      }),
    );
  });
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
});
afterEach(() => {
  cleanup();
  rs.useRealTimers();
  rs.restoreAllMocks();
});

/** What Settings does around the page: its title, and Back. */
function Host() {
  const { app } = useSettingsDialog();
  const [title, setTitle] = useState<string>();
  const [heading] = useState(() => ({
    current: null as HTMLHeadingElement | null,
  }));
  useEffect(() => {
    window.addEventListener("popstate", onSettingsPopState);
    return () => window.removeEventListener("popstate", onSettingsPopState);
  }, []);
  return (
    <>
      <h2
        tabIndex={-1}
        ref={(element) => {
          heading.current = element;
        }}
      >
        {title ?? "People"}
      </h2>
      <PeoplePage
        page={app}
        title={heading}
        focusSection={() => undefined}
        onTitle={setTitle}
      />
    </>
  );
}
function show(first: Accounts, { zh = false, page = "" } = {}) {
  view = first;
  client = new QueryClient();
  openSettingsDialog("people");
  if (page) openChatApp(page, "people");
  const tree = () => (
    <I18nContext.Provider
      value={{
        locale: zh ? "zh-CN" : "en-US",
        setLocale: () => undefined,
        t: zh ? zhCN : enUS,
      }}
    >
      <QueryClientProvider client={client}>
        <Host />
      </QueryClientProvider>
    </I18nContext.Provider>
  );
  const shown = render(tree());
  return { again: () => shown.rerender(tree()) };
}
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const press = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole("button", { name }));
const field = (name: string) => screen.getByLabelText<HTMLInputElement>(name);
const type = (name: string, value: string) =>
  fireEvent.change(field(name), { target: { value } });
const row = async (name: string) =>
  (await screen.findByText(name, { selector: "bdi" })).closest("li")!;
async function open(name: string) {
  await press(`Details: ${name}`);
  return screen.findByRole("dialog", { name });
}
const message = async () =>
  plain(
    (await screen.findByText(/This link is only for you|仅供你本人使用/))
      .textContent,
  );
const travelled = async (move: () => void) => {
  const landed = new Promise((resolve) =>
    window.addEventListener("popstate", resolve, { once: true }),
  );
  await act(async () => {
    move();
    await landed;
  });
};
const back = () => travelled(() => window.history.back());

/** As the server says it of somebody who was added and never signed in. */
const NEVER_CAME: Partial<Account> = {
  not_signed_in_yet: true,
  may: ["turn_off", "delete", "new_link", "change_name"],
  delete_loses: "nothing",
};

describe("where somebody has a link", () => {
  it.each<[string, Account, string, string[], string[]]>([
    [
      "the first, that works",
      linked({ kind: "first" }, NEVER_CAME),
      "Not signed in yet",
      ["Not signed in yet. The link works until December 29."],
      ["New link made", "Not signed in yet.Not"],
    ],
    [
      "the first, expired",
      linked(
        { kind: "first", state: "over", last_day: "2026-12-19" },
        NEVER_CAME,
      ),
      "Link has expired",
      ["Not signed in yet. The link ran out on December 19."],
      ["The old password"],
    ],
    [
      "a new one, that works",
      linked(),
      "New link not used yet",
      [
        "The new link is not used yet. It works until December 29.",
        "New link made by you, December 22.",
      ],
      ["Not signed in yet"],
    ],
    [
      "a new one, expired",
      linked({ state: "over", last_day: "2026-12-19" }),
      "Link has expired",
      [
        "The new link ran out on December 19. The old password no longer works.",
      ],
      [],
    ],
    [
      "one that ended before its day",
      linked({ state: "over", last_day: null, by: null }),
      "Link has expired",
      ["The link no longer works. Make a new one."],
      ["New link made", "ran out"],
    ],
  ])("%s", async (_, person, words, says, never) => {
    show(accounts([reader(), person]));
    const item = await row("Blake Rivers");
    expect(item.textContent).toBe(`BRBlake Rivers${words}New linkDetails`);
    expect(!!item.querySelector(".text-warn")).toBe(
      words === "Link has expired",
    );
    expect(screen.getAllByRole("listitem")[0]).toBe(item);
    const details = await open("Blake Rivers");
    for (const sentence of says)
      expect(within(details).getByText(sentence)).toBeTruthy();
    for (const sentence of never)
      expect(details.textContent).not.toContain(sentence);
    expect(
      within(details)
        .getAllByRole("button")
        .map((control) => control.textContent),
    ).toEqual([
      "Change name",
      "New link",
      "Done",
      // Turning off would keep the seat of an address that was mistyped.
      person.not_signed_in_yet ? "Delete account" : "Turn off account",
      "Close",
    ]);
  });
  it("says in Chinese what the button does, beside a link that is not used", async () => {
    show(accounts([reader(), linked()]), { zh: true });
    expect((await row("Blake Rivers")).textContent).toContain(
      "新链接尚未使用生成新链接详情",
    );
    await press("详情：Blake Rivers");
    const details = await screen.findByRole("dialog", { name: "Blake Rivers" });
    expect(
      within(details).getByRole("button", { name: "生成新链接" }),
    ).toBeTruthy();
  });
  it("says of an account that is off only that", async () => {
    show(
      accounts([
        turnedOff({
          ...linked({ state: "over", last_day: null }),
          state: "off",
          may: ["turn_on", "change_name"],
        }),
      ]),
    );
    expect((await row("Blake Rivers")).textContent).toContain("Turned off");
    const details = await open("Blake Rivers");
    expect(details.textContent).not.toContain("Make a new one");
    expect(within(details).queryByText("New link")).toBeNull();
  });
  it("offers a link and a name as the Gateway permits them", async () => {
    show(
      accounts([
        reader(),
        account({ may: ["turn_off", "change_name"], name: null }),
        account({ name: "Casey Holm" }),
      ]),
    );
    await row("someone@example.com");
    expect(screen.queryByText("New link")).toBeNull();
    const nameless = await open("someone@example.com");
    expect(within(nameless).getByText("Add a name")).toBeTruthy();
    expect(within(nameless).queryByText("New link")).toBeNull();
    fireEvent.click(within(nameless).getByText("Done"));
    const other = await open("Casey Holm");
    expect(within(other).queryByText(/name$/)).toBeNull();
  });
});

describe("a new link", () => {
  it("needs no question where the last was not used", async () => {
    show(accounts([reader(), linked()]));
    answer = made(true);
    await press("New link for Blake Rivers");
    expect(await message()).toBe(
      `Hi Blake, here is your new link for HartMesh. Choose a new password here:\n\n${LINK}\n\nThis link is only for you. It works until December 29.\nLater you sign in at ${window.location.origin} with blake.rivers@example.com.`,
    );
    expect(screen.getByRole("heading").textContent).toBe("Message for Blake");
    expect(
      screen.getByText(
        "Send this to Blake yourself, for example in a chat or by text message. HartMesh sends no email.",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/The link is shown only now\./).textContent).toBe(
      "The link is shown only now. If it gets lost, make a new one. The link you sent before no longer works.",
    );
    expect(posts).toEqual([
      {
        path: "/api/v1/people/blake.rivers/new-link",
        body: {
          act_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
          today: expect.stringMatching(/^2026-12-2\d$/),
        },
      },
    ]);
  });

  it("asks first where somebody has a password", async () => {
    show(accounts([reader(), account({ may: ["new_link"] })]));
    answer = made();
    const details = await open("Blake Rivers");
    fireEvent.click(within(details).getByText("New link"));
    const question = await screen.findByRole("dialog", {
      name: "Make a new link for Blake Rivers?",
    });
    expect(question.textContent).toContain(
      "Blake's present password stops working at once, and Blake is signed out everywhere. You then send Blake the new link.",
    );
    expect(question.textContent).not.toContain("administrator");
    expect(posts).toEqual([]);
    fireEvent.click(within(question).getByText("Make new link"));
    await message();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.textContent).not.toContain("you sent before");
    // The list can be older than the link, and the row then offers none.
    await back();
    expect(document.activeElement).toBe(button("Details: Blake Rivers"));
  });

  it("asks for one's own password, and keeps it only until it closes", async () => {
    show(
      accounts([
        reader(),
        linked({}, { administrator: { set_by: null }, own_password: true }),
      ]),
    );
    await press("New link for Blake Rivers");
    const question = await screen.findByRole("dialog");
    // The password of the other one is gone already.
    expect(question.textContent).not.toContain("present password");
    expect(question.textContent).toContain(
      "Blake is an administrator, so this asks for your own password.",
    );
    expect(document.activeElement).toBe(field("Your own password"));
    expect(field("Your own password")).toMatchObject({
      type: "password",
      autocomplete: "current-password",
    });
    const confirm =
      within(question).getByText<HTMLButtonElement>("Make new link");
    expect(confirm.disabled).toBe(true);
    fireEvent.click(within(question).getByText("Show"));
    expect(field("Your own password").type).toBe("text");
    type("Your own password", "wrong one");
    answer = refuses(403, "own_password_wrong");
    fireEvent.click(confirm);
    await within(question).findByRole("alert");
    // The row behind the question does not say it, too.
    expect(
      screen
        .getAllByRole("alert", { hidden: true })
        .map(({ textContent }) => textContent),
    ).toEqual(["That is not your password."]);
    expect(field("Your own password").getAttribute("aria-invalid")).toBe(
      "true",
    );
    expect(document.activeElement).toBe(field("Your own password"));
    answer = refuses(429, "too_many_tries");
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        "Too many tries. Wait a few minutes, then try again.",
      ),
    );
    fireEvent.click(within(question).getByText("Cancel"));
    await press("New link for Blake Rivers");
    expect(field("Your own password").value).toBe("");
    expect(screen.queryByRole("alert")).toBeNull();
    type("Your own password", "right one");
    answer = made();
    fireEvent.click(screen.getByText("Make new link"));
    await message();
    expect(posts.map(({ body }) => body.own_password)).toEqual([
      "wrong one",
      "wrong one",
      "right one",
    ]);
    expect(
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((q) => q.state),
      ),
    ).not.toContain("right one");
  });

  it("asks for the password when the Gateway wants it only then", async () => {
    show(accounts([reader(), linked()]));
    answer = refuses(403, "own_password_required");
    await press("New link for Blake Rivers");
    await screen.findByLabelText("Your own password");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    [refuses(503, "busy"), "The link could not be made. Try again."],
    [
      refuses(422, "wrong_date"),
      "The date on this device is wrong. Correct it and try again.",
    ],
  ])("says at the row why there is none", async (refusal, words) => {
    show(accounts([reader(), linked()]));
    answer = refusal;
    await press("New link for Blake Rivers");
    expect((await screen.findByRole("alert")).textContent).toBe(words);
    expect(within(await row("Blake Rivers")).getByRole("alert")).toBeTruthy();
    expect(button("New link for Blake Rivers")).toBeTruthy();
  });

  it("says that a link was made whose answer got lost, and tells nobody of one never sent", async () => {
    show(accounts([reader(), account({ may: ["new_link"] })]));
    answer = () => Promise.reject(new TypeError("Failed to fetch"));
    done = true;
    const details = await open("Blake Rivers");
    fireEvent.click(within(details).getByText("New link"));
    fireEvent.click(await screen.findByText("Make new link"));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The new link was made, but it did not arrive here. Make another one.",
    );
    answer = made(true);
    fireEvent.click(screen.getByText("Make new link"));
    await message();
    expect(document.body.textContent).not.toContain("you sent before");
  });
});

describe("a refusal", () => {
  const brought: string[] = [];
  beforeEach(() => {
    brought.length = 0;
    rs.spyOn(Element.prototype, "scrollIntoView").mockImplementation(function (
      this: Element,
    ) {
      brought.push(this.textContent);
    });
  });
  /** Until nothing more is asked for in the frames that follow. */
  const frames = () =>
    act(() => new Promise((resolve) => setTimeout(resolve, 100)));
  const times = (words: string) =>
    brought.filter((text) => text === words).length;

  it("comes into view each time, and leaves the field its focus", async () => {
    const words = "That is not your password.";
    show(accounts([reader(), linked({}, { own_password: true })]));
    await press("New link for Blake Rivers");
    await screen.findByLabelText("Your own password");
    type("Your own password", "wrong");
    answer = refuses(403, "own_password_wrong");
    for (const time of [1, 2]) {
      field("Your own password").focus();
      await press("Make new link");
      await within(screen.getByRole("dialog")).findByText(words);
      await frames();
      expect(times(words)).toBe(time);
      // The field was brought there before it, and not after.
      expect(brought.at(-1)).toBe(words);
      expect(document.activeElement).toBe(field("Your own password"));
    }
  });
  it("comes into view under a name", async () => {
    show(accounts([reader(), linked()]));
    const details = await open("Blake Rivers");
    fireEvent.click(within(details).getByText("Change name"));
    await screen.findByLabelText("Name");
    type("Name", "blake@example.com");
    answer = refuses(422, "not_understood");
    await press("Save");
    const refusal = await screen.findByText(
      "A name can't be an email address.",
    );
    await frames();
    expect(times("A name can't be an email address.")).toBe(1);
    const hint = screen.getByText("Everybody here can see this name.");
    expect(field("Name").getAttribute("aria-invalid")).toBe("true");
    expect(field("Name").getAttribute("aria-describedby")).toBe(
      `${refusal.id} ${hint.id}`,
    );
    expect(document.activeElement).toBe(field("Name"));
    // Before the hint, so next to the field.
    expect(
      refusal.compareDocumentPosition(hint) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    type("Name", "Blake");
    expect(field("Name").hasAttribute("aria-invalid")).toBe(false);
  });
  it("blames no name where it could only not be saved", async () => {
    show(accounts([reader(), linked()]));
    const details = await open("Blake Rivers");
    fireEvent.click(within(details).getByText("Change name"));
    await screen.findByLabelText("Name");
    type("Name", "Blake");
    answer = refuses(503, "busy");
    await press("Save");
    await screen.findByText("The name could not be saved. Try again.");
    expect(field("Name").hasAttribute("aria-invalid")).toBe(false);
  });
  it("at a row is said there while Details of somebody else are open", async () => {
    show(accounts([reader(), linked(), account({ name: "Omar Finch" })]));
    let refuse: (answer: Response) => void = () => undefined;
    answer = () => new Promise((resolve) => (refuse = resolve));
    await press("New link for Blake Rivers");
    await open("Omar Finch");
    refuse(Response.json({ detail: { code: "busy" } }, { status: 503 }));
    await waitFor(() =>
      expect(
        screen
          .getAllByRole("alert", { hidden: true })
          .map(({ textContent }) => textContent),
      ).toEqual(["The link could not be made. Try again."]),
    );
  });
  it("comes into view on the page for somebody new, also where nothing was sent", async () => {
    show(accounts([reader()]), { page: "add" });
    await screen.findByLabelText("Their email address");
    await frames();
    expect(brought).toEqual([]);
    for (const time of [1, 2]) {
      await press("Add person");
      await frames();
      expect(times((await screen.findByRole("alert")).textContent)).toBe(time);
    }
    expect(posts).toEqual([]);
    type("Their email address", "casey@example.com");
    answer = refuses(400, "email_already_exists");
    await press("Add person");
    const here = "casey@example.com is here already.";
    await screen.findByText(here);
    await frames();
    expect(times(here)).toBe(1);
  });
});

describe("the key of a link", () => {
  const everywhere = () =>
    [
      window.location.href,
      JSON.stringify(window.history.state),
      JSON.stringify({ ...window.localStorage }),
      JSON.stringify({ ...window.sessionStorage }),
      document.cookie,
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map(({ queryKey, state }) => [queryKey, state]),
      ),
      JSON.stringify(client.getMutationCache().getAll()),
    ].join("\n");
  const gone = () => {
    expect(document.documentElement.outerHTML).not.toContain(KEY);
    expect(everywhere()).not.toContain(KEY);
  };
  const shown = async () => {
    const logs = (["log", "info", "warn", "error", "debug"] as const).map(
      (level) => rs.spyOn(console, level),
    );
    const page = show(accounts([reader(), linked()]));
    answer = made();
    await press("New link for Blake Rivers");
    await message();
    expect(everywhere()).not.toContain(KEY);
    for (const log of logs)
      expect(JSON.stringify(log.mock.calls)).not.toContain(KEY);
    return page;
  };

  it("is gone after Done, and Forward does not bring it back", async () => {
    await shown();
    expect(window.location.search).toBe("?settings=people");
    await travelled(() => fireEvent.click(button("Done")));
    await row("Blake Rivers");
    gone();
    expect(document.activeElement).toBe(button("New link for Blake Rivers"));
    await travelled(() => window.history.forward());
    await waitFor(() => expect(screen.getByRole("list")).toBeTruthy());
    gone();
  });
  it("is gone after Back", async () => {
    await shown();
    await back();
    await row("Blake Rivers");
    gone();
  });
  it("is gone when somebody else is signed in", async () => {
    const { again } = await shown();
    me = { ...me, id: "omar.finch" };
    again();
    await waitFor(gone);
  });
  it("is gone when the browser puts the page away", async () => {
    await shown();
    act(() => void window.dispatchEvent(new Event("pagehide")));
    await waitFor(gone);
    // The next one is shown all the same.
    await press("New link for Blake Rivers");
    await message();
  });
  it("is gone when the administrator is none any more", async () => {
    await shown();
    act(() => {
      client.setQueryData(["accounts", "iris.vale", "admin"], null);
    });
    await waitFor(gone);
  });
});

describe("adding a person", () => {
  const page = (people = [reader()], changes: Partial<Accounts> = {}) =>
    show(accounts(people, changes), { page: "add" });
  const send = () => press("Add person");

  it("leads to the message at once, and Back from there to the list", async () => {
    page();
    await screen.findByLabelText("Their email address");
    type("Their email address", "casey@example.com");
    type("Name", "Casey Holm");
    expect(screen.getByLabelText("Name").getAttribute("aria-describedby")).toBe(
      screen.getByText(/^Optional\. It tells people apart/).id,
    );
    answer = added;
    await send();
    expect(await message()).toBe(
      `Hi Casey, HartMesh is our AI assistant for work. Choose your password here:\n\n${LINK}\n\nThis link is only for you. It works until December 29.\nLater you sign in at ${window.location.origin} with casey@example.com.`,
    );
    expect(posts[0]!.path).toBe("/api/v1/auth/users");
    expect(window.location.search).toBe("?settings=people");
    await back();
    await row("Iris Vale");
    expect(window.location.search).toBe("?settings=people");
  });
  it("greets without a name, in Chinese too", async () => {
    page();
    await screen.findByLabelText("Their email address");
    type("Their email address", "casey@example.com");
    answer = added;
    await send();
    expect(await message()).toMatch(/^Hi, HartMesh is/);
    expect(screen.getByRole("heading").textContent).toBe(
      "Message for casey@example.com",
    );
    cleanup();
    window.history.replaceState(null, "", "/");
    syncSettingsLocation();
    show(accounts([reader()]), { zh: true, page: "add" });
    await screen.findByLabelText("对方的邮箱地址");
    expect(screen.getByRole("heading").textContent).toBe("添加人员");
    type("对方的邮箱地址", "casey@example.com");
    type("姓名", "王小明");
    fireEvent.click(button("添加"));
    expect(await message()).toBe(
      `王小明，你好！HartMesh 是我们工作用的 AI 助手。请在这里设置你的密码：\n\n${LINK}\n\n此链接仅供你本人使用，有效期至 12月29日。\n之后请在 ${window.location.origin} 使用 casey@example.com 登录。`,
    );
  });
  it.each([
    ["", "Type their email address."],
    ["casey", "This is not an email address."],
  ])("refuses %j before it asks", async (value, words) => {
    page();
    await screen.findByLabelText("Their email address");
    type("Their email address", value);
    type("Name", "Casey Holm");
    await send();
    expect((await screen.findByRole("alert")).textContent).toBe(words);
    expect(document.activeElement).toBe(field("Their email address"));
    expect(field("Name").value).toBe("Casey Holm");
    expect(posts).toEqual([]);
    type("Their email address", "casey@example.com");
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it.each([
    [refuses(422, "not_an_address"), "This is not an email address."],
    [refuses(422, "not_understood"), "A name can't be an email address."],
    [refuses(503, "busy"), "The person could not be added. Try again."],
    [
      refuses(409, "no_seats_left"),
      /^All 200 seats are in use\. Ask Acme for more seats/,
    ],
    [
      () => Promise.reject(new TypeError("Failed to fetch")),
      "It was not saved. Check your connection and try again.",
    ],
  ])(
    "keeps what was typed when it is refused",
    async (refusal, words) => {
      page();
      await screen.findByLabelText("Their email address");
      type("Their email address", "casey@example.com");
      type("Name", "Casey Holm");
      answer = refusal;
      await send();
      const alert = await screen.findByRole("alert", {}, { timeout: 9_000 });
      expect(alert.textContent).toMatch(words);
      expect(field("Their email address").value).toBe("casey@example.com");
      expect(field("Name").value).toBe("Casey Holm");
    },
    12_000,
  );
  it("shows who is here already, and leads to Details", async () => {
    page([reader(), turnedOff()]);
    await screen.findByLabelText("Their email address");
    type("Their email address", "Blake.Rivers@Example.com");
    answer = refuses(400, "email_already_exists");
    await send();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Blake.Rivers@Example.com is here already.Blake Rivers is turned off. Turn the account on again instead.Details",
    );
    await travelled(() =>
      fireEvent.click(within(alert).getByRole("button", { name: /Details/ })),
    );
    expect(
      await screen.findByRole("dialog", { name: "Blake Rivers" }),
    ).toBeTruthy();
  });
  it("does not call it a failure when only the answer was lost", async () => {
    page();
    await screen.findByLabelText("Their email address");
    type("Their email address", "casey@example.com");
    answer = () => {
      view = accounts([
        reader(),
        linked(
          { kind: "first" },
          { id: "c", name: null, email: "casey@example.com" },
        ),
      ]);
      return Promise.reject(new TypeError("Failed to fetch"));
    };
    await send();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("casey@example.com is here already.Details");
    // Nobody has the link that went with the answer.
    fireEvent.click(within(alert).getByRole("button"));
    const details = await screen.findByRole("dialog");
    answer = made(true);
    fireEvent.click(within(details).getByText("New link"));
    await message();
    expect(document.body.textContent).not.toContain("you sent before");
  });
  it("keeps what is typed when the link of a row comes late", async () => {
    show(accounts([reader(), linked()]));
    let arrive = () => undefined as void;
    answer = () =>
      new Promise((resolve) => {
        arrive = () => void made()().then(resolve);
      });
    await press("New link for Blake Rivers");
    await press("Add a person");
    await screen.findByLabelText("Their email address");
    type("Their email address", "casey@example.com");
    await act(async () => arrive());
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(field("Their email address").value).toBe("casey@example.com");
    // The new person's link first, then the one that waited.
    answer = added;
    await send();
    expect(await message()).toContain("casey@example.com");
    expect(document.body.textContent).not.toContain("blake.rivers@");
    await back();
    await waitFor(() =>
      expect(document.body.textContent).toContain(
        "sign in at http://localhost with blake.rivers@example.com".replace(
          "http://localhost",
          window.location.origin,
        ),
      ),
    );
    await back();
    await row("Blake Rivers");
    expect(document.documentElement.outerHTML).not.toContain(KEY);
    await waitFor(() =>
      expect(document.activeElement?.getAttribute("aria-label")).toBe(
        "New link for Blake Rivers",
      ),
    );
  });
  it("shows a late link once the page is left without a word", async () => {
    show(accounts([reader(), linked()]));
    let arrive = () => undefined as void;
    answer = () =>
      new Promise((resolve) => {
        arrive = () => void made()().then(resolve);
      });
    await press("New link for Blake Rivers");
    await press("Add a person");
    await screen.findByLabelText("Their email address");
    await act(async () => arrive());
    await back();
    expect(await message()).toContain(KEY);
  });
  it("is the released form while the Gateway makes no links", async () => {
    page([fromOlderGateway(reader())]);
    await waitFor(() => expect(client.isFetching()).toBe(0));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.queryByLabelText("Name")).toBeNull();
  });
  it("does not stand at its address where nobody has a password", async () => {
    show(
      accounts([reader()], {
        begin: { password: false, company: { name: null } },
      }),
    );
    await row("Iris Vale");
    act(() => openChatApp("add", "people"));
    await row("Iris Vale");
    expect(screen.queryByLabelText("Their email address")).toBeNull();
  });
});

describe("a name", () => {
  const named = (name: string | null) =>
    account({
      name,
      email: "blake@example.com",
      id: "b",
      may: ["change_name"],
    });
  it("is corrected in Details, once it differs", async () => {
    show(accounts([reader(), named("Blake Rivers")]));
    const details = await open("Blake Rivers");
    fireEvent.click(within(details).getByText("Change name"));
    const question = await screen.findByRole("dialog", { name: "Change name" });
    expect(question.textContent).toContain("blake@example.com");
    expect(question.textContent).toContain("Everybody here can see this name.");
    expect(field("Name")).toMatchObject({
      value: "Blake Rivers",
      maxLength: 200,
    });
    expect(document.activeElement).toBe(field("Name"));
    answer = refuses(422, "not_understood");
    type("Name", "ana@example.com");
    fireEvent.click(within(question).getByText("Save"));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "A name can't be an email address.",
    );
    type("Name", " Blake Moor ");
    const person = named("Blake Moor");
    answer = () => {
      view = accounts([reader(), person]);
      return answers({ act: { act_id: "x", done: true }, person })();
    };
    fireEvent.click(within(question).getByText("Save"));
    await screen.findByRole("dialog", { name: "Blake Moor" });
    expect(posts.map(({ path, body }) => [path, body.name])).toEqual([
      ["/api/v1/people/b/name", "ana@example.com"],
      ["/api/v1/people/b/name", "Blake Moor"],
    ]);
    // Another name is another act, or the Gateway would keep the first.
    expect(posts[0]!.body.act_id).not.toBe(posts[1]!.body.act_id);
    fireEvent.click(screen.getByText("Change name"));
    fireEvent.click(await screen.findByText("Save"));
    await waitFor(() => expect(screen.getAllByRole("dialog")).toHaveLength(1));
    expect(posts).toHaveLength(2);
  });
  it("is taken away by an empty field", async () => {
    show(accounts([reader(), named("Blake Rivers")]));
    await open("Blake Rivers");
    fireEvent.click(screen.getByText("Change name"));
    await screen.findByRole("dialog", { name: "Change name" });
    type("Name", "  ");
    answer = () => {
      view = accounts([reader(), named(null)]);
      return answers({
        act: { act_id: "x", done: true },
        person: named(null),
      })();
    };
    fireEvent.click(screen.getByText("Save"));
    await screen.findByRole("dialog", { name: "blake@example.com" });
    expect(posts[0]!.body.name).toBeNull();
  });
});

it("says what deleting does to a link", async () => {
  const waiting = linked(
    { kind: "first" },
    {
      not_signed_in_yet: true,
      may: ["delete"],
      delete_loses: "nothing",
    },
  );
  show(accounts([reader(), waiting]));
  await open("Blake Rivers");
  fireEvent.click(screen.getByText("Delete account"));
  const question = await screen.findByRole("dialog", {
    name: "Delete the account of Blake Rivers?",
  });
  expect(question.textContent).toContain(
    "Blake never signed in, so nothing is lost. A link made for Blake stops working.",
  );
});

it("leads back from the message by its own button", async () => {
  show(accounts([reader(), linked()]));
  answer = made();
  await press("New link for Blake Rivers");
  await message();
  await travelled(backFromChatApp);
  await row("Blake Rivers");
});
