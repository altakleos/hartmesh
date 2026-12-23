import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { StrictMode } from "react";

rs.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("not found");
  },
}));

import { StartPage } from "@/components/auth/start-page";
import { forgetKey, passwordLinkScript } from "@/core/auth/password-link";
import { RuntimeProductProvider } from "@/core/product/context";
import { DEFAULT_IDENTITY } from "@/core/product/identity";

const KEY = "Aa1Bb2Cc3Dd4Ee5Ff6Gg7H";
const PASSWORD = "a-long-enough-one";
const CHECK = "/api/v1/auth/links/check";
const CHOOSE = "/api/v1/auth/links/choose";
const SIGN_IN = "/api/v1/auth/login/local";
const SIGN_OUT = "/api/v1/auth/logout";
const ME = "/api/v1/auth/me";

type Answer = [status: number, body?: unknown] | "lost";
const refused = (status: number, code: string): Answer => [
  status,
  { detail: { code, message: "INTERNAL" } },
];
const works = (more = {}): Answer => [
  200,
  { kind: "first", address: "ana@example.com", signed_in: null, ...more },
];
const beside = works({
  signed_in: { name: "Ben Berg", address: "ben@example.com" },
});
const dead = refused(410, "link_dead");
const done: Answer = [200, { expires_in: 1, needs_setup: false }];

let sent: { path: string; body: string }[];
let answers: Record<string, Answer[]>;
let closeDocument: () => void = () => undefined;
const replace = rs.fn();
const paths = () => sent.map(({ path }) => path);

/** Each address gives its answers in order and then repeats the last one. */
function server(next: Record<string, Answer[]>) {
  sent = [];
  answers = next;
}

function press(link: string) {
  window.location.hash = link;
}

function open(link: string | null = KEY, signedIn: string | null = null) {
  window.history.replaceState(null, "", link ? `/start#${link}` : "/start");
  // The document's head does this before anything else runs.
  const listening = rs.spyOn(window, "addEventListener");
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(passwordLinkScript())();
  closeDocument = () =>
    listening.mock.calls.forEach(([name, listener]) =>
      window.removeEventListener(name, listener),
    );
  return render(
    <StrictMode>
      <RuntimeProductProvider initialLocale="en-US" snapshot={DEFAULT_IDENTITY}>
        <StartPage signedIn={signedIn} />
      </RuntimeProductProvider>
    </StrictMode>,
  );
}

const heading = (name: string) => screen.findByRole("heading", { name });
const button = (name: string) => screen.getByRole("button", { name });
const field = () =>
  screen.getByLabelText<HTMLInputElement>("Choose a password");

/** Nobody may choose a password without being told whose account it is for. */
function expectTold(address: string, save = "Save and sign in") {
  const told = screen.getByText(address, { selector: "strong" });
  const saving = button(save);
  expect(
    told.compareDocumentPosition(saving) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  // Also heard by somebody who goes from field to field and skips the text.
  for (const control of [field(), saving]) {
    const heard = control
      .getAttribute("aria-describedby")
      ?.split(" ")
      .map((id) => document.getElementById(id)?.textContent);
    expect(heard?.[0]).toBe(`You sign in as ${address}.`);
  }
}

async function choose(password = PASSWORD) {
  await heading("Set up your account");
  fireEvent.change(field(), { target: { value: password } });
  fireEvent.click(button("Save and sign in"));
}

beforeEach(() => {
  replace.mockReset();
  rs.spyOn(window.location, "replace").mockImplementation(replace);
  rs.stubGlobal(
    "fetch",
    rs.fn(async (path: string, init: RequestInit) => {
      sent.push({ path, body: `${init.body as string}` });
      const list = answers[path];
      // The effects of a page under development run twice, so its first look does too.
      const answer = list && list.length > 1 ? list.shift() : list?.[0];
      if (!answer) throw new Error(`nobody expected ${path}`);
      if (answer === "lost") throw new TypeError("connection lost");
      return new Response(
        JSON.stringify(answer[1] ?? { detail: "Not Found" }),
        {
          status: answer[0],
        },
      );
    }),
  );
  window.localStorage.clear();
  window.sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  closeDocument();
  forgetKey();
  rs.restoreAllMocks();
  rs.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("what a link leads to", () => {
  it.each([
    ["first", "Set up your account"],
    ["new", "Choose a new password"],
  ])("asks for a password (%s)", async (kind, title) => {
    server({ [CHECK]: [works({ kind })] });
    open();
    await heading(title);
    expect(screen.getByRole("main").textContent).toContain(
      "You sign in as ana@example.com.",
    );
    expect(field().autocomplete).toBe("new-password");
    const name = document.querySelector<HTMLInputElement>(
      "input[autocomplete=username]",
    );
    expect(name?.value).toBe("ana@example.com");
    expect(name?.form).toBe(field().form);
    expect(new Set(paths())).toEqual(new Set([CHECK]));
    expect(JSON.parse(sent[0]!.body)).toEqual({ key: KEY });
  });

  it.each([
    ["is dead", dead],
    ["is no key at all", refused(422, "not_understood")],
    ["is of a time before company accounts", refused(403, "sign_on_required")],
  ])("offers to sign in when it %s", async (_how, answer) => {
    server({ [CHECK]: [answer] });
    open();
    await heading("This link no longer works");
    screen.getByText("Sign in, or ask an administrator for a new one.");
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveProperty(
      "pathname",
      "/login",
    );
  });

  it("says who is signed in when a dead link is opened", async () => {
    server({ [CHECK]: [dead] });
    open(KEY, "Ben Berg");
    await screen.findByText("You are signed in as Ben Berg.");
    expect(screen.getByRole("link", { name: "Open HartMesh" })).toHaveProperty(
      "pathname",
      "/workspace",
    );
  });

  it.each([
    ["no answer", "lost" as const],
    ["a failure", [502] as Answer],
    ["busy", refused(503, "busy")],
  ])("can look again after %s", async (_how, answer) => {
    server({ [CHECK]: [answer] });
    open();
    await heading("HartMesh cannot reach its server.");
    server({ [CHECK]: [works()] });
    fireEvent.click(button("Try again"));
    await heading("Set up your account");
    expect(paths()).toEqual([CHECK]);
  });

  it("asks to wait after too many tries, and can look again", async () => {
    server({ [CHECK]: [refused(429, "too_many_tries")] });
    open();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Too many tries. Wait a few minutes, then try again.",
    );
    server({ [CHECK]: [works()] });
    fireEvent.click(button("Try again"));
    await heading("Set up your account");
  });

  it("asks for the link again when there is no key, and never guesses one", async () => {
    server({ [CHECK]: [refused(422, "not_understood")] });
    open(null);
    await heading("Open the link in your message again.");
    expect(sent.every(({ body }) => body === "{}")).toBe(true);
  });

  it.each([KEY, null])(
    "is not there while the server knows no links (%s)",
    async (link) => {
      rs.spyOn(console, "error").mockImplementation(() => undefined);
      server({ [CHECK]: [[404]] });
      const failed = new Promise((resolve) =>
        window.addEventListener("error", resolve, { once: true }),
      );
      open(link);
      expect(((await failed) as ErrorEvent).message).toContain("not found");
    },
  );
});

describe("somebody else is signed in", () => {
  it("names both and looks again after signing out", async () => {
    server({ [CHECK]: [beside] });
    open();
    await heading("This link is for somebody else");
    screen.getByText(
      "It is for ana@example.com. In this browser you are signed in as Ben Berg.",
    );
    server({ [SIGN_OUT]: [[200]], [CHECK]: [works()] });
    sessionStorage.setItem("pendingChatCodes", "of Ben");
    fireEvent.click(button("Sign out"));
    await heading("Set up your account");
    expect(paths()).toEqual([SIGN_OUT, CHECK]);
    expect(JSON.parse(sent[1]!.body)).toEqual({ key: KEY });
    expect(sessionStorage.getItem("pendingChatCodes")).toBeNull();
  });

  it("names nobody any longer when the link died while signing out", async () => {
    server({ [CHECK]: [beside] });
    open(KEY, "Ben Berg");
    await heading("This link is for somebody else");
    server({ [SIGN_OUT]: [[200]], [CHECK]: [dead], [ME]: [[401]] });
    fireEvent.click(button("Sign out"));
    await heading("This link no longer works");
    screen.getByText("Sign in, or ask an administrator for a new one.");
    screen.getByRole("link", { name: "Sign in" });
    expect(paths()).toEqual([SIGN_OUT, CHECK, ME]);
  });

  it("uses the address of somebody without a name", async () => {
    server({
      [CHECK]: [
        works({ signed_in: { name: null, address: "ben@example.com" } }),
      ],
    });
    open();
    await screen.findByText(/you are signed in as ben@example\.com\./);
  });

  it("notices who signed in elsewhere in the meantime", async () => {
    server({
      [CHECK]: [works()],
      [CHOOSE]: [refused(409, "signed_in_as_other")],
    });
    open();
    await heading("Set up your account");
    answers[CHECK] = [beside];
    await choose();
    await heading("This link is for somebody else");
    expect(paths().slice(-2)).toEqual([CHOOSE, CHECK]);
  });

  it("says nothing untrue when signing out fails", async () => {
    server({ [CHECK]: [beside], [SIGN_OUT]: ["lost"] });
    open();
    await heading("This link is for somebody else");
    sent = [];
    fireEvent.click(button("Sign out"));
    await heading("HartMesh cannot reach its server.");
    expect(paths()).toEqual([SIGN_OUT]);
  });
});

describe("choosing", () => {
  it("signs in and goes to a new chat", async () => {
    server({ [CHECK]: [works()], [CHOOSE]: [done] });
    open();
    await choose();
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/workspace/chats/new"),
    );
    expect(JSON.parse(sent.at(-1)!.body)).toEqual({
      key: KEY,
      password: PASSWORD,
      remember_me: true,
    });
    expect(button("Signing in…")).toHaveProperty("disabled", true);
    expectTold("ana@example.com", "Signing in…");
    // Should the page be seen once more, it holds nothing any longer.
    server({ [CHECK]: [refused(422, "not_understood")] });
    act(() => {
      window.dispatchEvent(
        Object.assign(new Event("pageshow"), { persisted: true }),
      );
    });
    await heading("Open the link in your message again.");
    expect(sent).toEqual([{ path: CHECK, body: "{}" }]);
  });

  it("sends once, however often the button is pressed", async () => {
    server({ [CHECK]: [works()], [CHOOSE]: [done] });
    open();
    await choose();
    fireEvent.submit(field().form!);
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(paths().filter((path) => path === CHOOSE)).toHaveLength(1);
  });

  it.each([
    ["", "Type your password."],
    ["short", "Use at least 8 characters."],
    ["😀😀😀😀", "Use at least 8 characters."],
  ])("sends nothing for %j", async (password, message) => {
    server({ [CHECK]: [works()] });
    open();
    await choose(password);
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    expect(document.activeElement).toBe(field());
    expect(paths()).not.toContain(CHOOSE);
  });

  it.each([
    [
      refused(422, "password_too_common"),
      "That password is too common. Choose another.",
    ],
    [refused(422, "password_too_short"), "Use at least 8 characters."],
    [
      refused(422, "not_understood"),
      "Your password could not be saved. Try again.",
    ],
    [
      refused(429, "too_many_tries"),
      "Too many tries. Wait a few minutes, then try again.",
    ],
  ])("keeps what was typed after a refusal (%j)", async (answer, message) => {
    server({ [CHECK]: [works()], [CHOOSE]: [answer] });
    open();
    await choose();
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    expect(field().value).toBe(PASSWORD);
    expect(document.activeElement).toBe(field());
    expectTold("ana@example.com");
    expect(paths()).not.toContain(SIGN_IN);
    screen.getByText("ana@example.com");
  });

  it("tells when the link was used in the meantime", async () => {
    server({ [CHECK]: [works()], [CHOOSE]: [dead] });
    open();
    await choose();
    await heading("This link no longer works");
    expect(paths()).not.toContain(SIGN_IN);
  });
});

describe("the answer to choosing is lost", () => {
  async function lose(next: Record<string, Answer[]>, how: Answer = "lost") {
    server({ [CHECK]: [works()] });
    open();
    await heading("Set up your account");
    server({ [CHOOSE]: [how], ...next });
    await choose();
  }

  it("signs in with what was typed", async () => {
    await lose({ [SIGN_IN]: [[200]] });
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/workspace/chats/new"),
    );
    expect(paths()).toEqual([CHOOSE, SIGN_IN]);
    expect(Object.fromEntries(new URLSearchParams(sent[1]!.body))).toEqual({
      username: "ana@example.com",
      password: PASSWORD,
      remember_me: "true",
    });
  });

  it.each([
    [works(), "Your password could not be saved. Try again.", []],
    [dead, "This link no longer works", [ME]],
  ])("looks at the link once that is refused", async (now, told, more) => {
    await lose({
      [SIGN_IN]: [refused(401, "invalid_credentials")],
      [CHECK]: [now],
    });
    await screen.findByText(told);
    expect(paths()).toEqual([CHOOSE, SIGN_IN, CHECK, ...more]);
  });

  it("asks who is signed in when that answer is lost too", async () => {
    await lose({ [SIGN_IN]: ["lost"] });
    await heading("HartMesh cannot reach its server.");
    server({
      [CHECK]: [dead],
      [ME]: [[200, { name: null, email: "ana@example.com" }]],
    });
    fireEvent.click(button("Try again"));
    await heading("This link no longer works");
    screen.getByText("You are signed in as ana@example.com.");
    expect(paths()).toEqual([CHECK, ME]);
  });

  it("tries no other password once one try may have been wrong", async () => {
    await lose({ [SIGN_IN]: ["lost"] });
    await heading("HartMesh cannot reach its server.");
    server({ [CHECK]: [works()] });
    fireEvent.click(button("Try again"));
    await screen.findByText("Your password could not be saved. Try again.");
    server({ [CHOOSE]: ["lost"], [CHECK]: [dead] });
    await choose("another-long-one");
    await heading("This link no longer works");
    expect(paths()).toEqual([CHOOSE, CHECK, ME]);
  });

  it("signs in later when it had to wait and nothing was tried", async () => {
    await lose({ [SIGN_IN]: [[429]] });
    await screen.findByText("Too many tries.");
    server({ [CHECK]: [dead], [SIGN_IN]: [[200]] });
    fireEvent.click(button("Try again"));
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(paths()).toEqual([CHECK, SIGN_IN]);
  });

  it("makes no second wrong try", async () => {
    await lose({
      [SIGN_IN]: [refused(401, "invalid_credentials")],
      [CHECK]: ["lost"],
    });
    await heading("HartMesh cannot reach its server.");
    server({ [CHECK]: [dead] });
    fireEvent.click(button("Try again"));
    await heading("This link no longer works");
    expect(paths()).toEqual([CHECK, ME]);
  });

  it("does not call the link dead while signing in has to wait", async () => {
    await lose({ [SIGN_IN]: [[429]], [CHECK]: [dead] });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Too many tries.",
    );
  });

  it("asks the link first when the server said that it was busy", async () => {
    await lose({ [CHECK]: [works()] }, refused(503, "busy"));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Your password could not be saved. Try again.",
    );
    expect(paths()).toEqual([CHOOSE, CHECK]);
    expect(field().value).toBe(PASSWORD);
    expectTold("ana@example.com");
  });
});

describe("the page stays open", () => {
  it("shows a second link that is pressed in the same tab", async () => {
    server({ [CHECK]: [dead] });
    open();
    await heading("This link no longer works");
    server({ [CHECK]: [works({ address: "dora@example.com" })] });
    act(() => press("Another1Key2Of3Dora4567"));
    await screen.findByText("dora@example.com");
    expect(window.location.hash).toBe("");
    expect(JSON.parse(sent[0]!.body)).toEqual({
      key: "Another1Key2Of3Dora4567",
    });
    expectTold("dora@example.com");
  });

  it("ignores what comes late for the link before", async () => {
    server({ [CHECK]: [works()] });
    open();
    await heading("Set up your account");
    let late: (answer: Response) => void = () => undefined;
    let sending: AbortSignal | null | undefined;
    rs.mocked(fetch).mockImplementationOnce((_, init) => {
      sending = init?.signal;
      return new Promise((resolve) => (late = resolve));
    });
    await choose();
    server({ [CHECK]: [works({ kind: "new", address: "dora@example.com" })] });
    act(() => press("Another1Key2Of3Dora4567"));
    await heading("Choose a new password");
    expect(sending?.aborted).toBe(true);
    await act(async () => late(new Response("{}", { status: 410 })));
    screen.getByRole("heading", { name: "Choose a new password" });
    expect(field().value).toBe("");
  });

  it.each(["choosing", "signing in"])(
    "drops the first link and its password when a second comes while %s",
    async (step) => {
      server({ [CHECK]: [works()], [CHOOSE]: ["lost"] });
      open();
      await heading("Set up your account");
      let lose: (error: Error) => void = () => undefined;
      const answer = rs.mocked(fetch).getMockImplementation()!;
      const last = step === "choosing" ? CHOOSE : SIGN_IN;
      rs.mocked(fetch).mockImplementation((path, init) =>
        path === last
          ? new Promise((_, reject) => (lose = reject))
          : answer(path, init),
      );
      await choose();
      await act(async () => undefined);
      server({ [CHECK]: [works({ address: "dora@example.com" })] });
      act(() => press("Another1Key2Of3Dora4567"));
      await screen.findByText("dora@example.com");
      rs.mocked(fetch).mockImplementation(answer);
      await act(async () => lose(new TypeError("connection lost")));
      expect(paths()).toEqual([CHECK]);
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );

  it("does not try the password of the first link for the second", async () => {
    server({ [CHECK]: [works()], [CHOOSE]: ["lost"], [SIGN_IN]: ["lost"] });
    open();
    await choose();
    await heading("HartMesh cannot reach its server.");
    server({ [CHECK]: [dead] });
    act(() => press("Another1Key2Of3Dora4567"));
    await heading("This link no longer works");
    expect(paths()).toEqual([CHECK, ME]);
  });

  it("leaves the way to the content alone", async () => {
    server({ [CHECK]: [works()] });
    open();
    await heading("Set up your account");
    sent = [];
    act(() => press("auth-content"));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(window.location.hash).toBe("#auth-content");
    expect(sent).toEqual([]);
  });

  it("looks again when the browser brings the page back", async () => {
    server({ [CHECK]: [works()] });
    open();
    await heading("Set up your account");
    server({ [CHECK]: [dead] });
    act(() => {
      window.dispatchEvent(
        Object.assign(new Event("pageshow"), { persisted: true }),
      );
    });
    await heading("This link no longer works");
    expect(JSON.parse(sent[0]!.body)).toEqual({ key: KEY });
  });
});

it("leaves the key nowhere", async () => {
  const said = ["log", "info", "warn", "error"].map((level) =>
    rs.spyOn(console, level as "log").mockImplementation(() => undefined),
  );
  server({ [CHECK]: [works()], [CHOOSE]: ["lost"], [SIGN_IN]: ["lost"] });
  open();
  expect(window.location.href).not.toContain(KEY);
  await choose();
  await heading("HartMesh cannot reach its server.");
  const left = JSON.stringify([
    window.location.href,
    window.history.state,
    { ...window.localStorage },
    { ...window.sessionStorage },
    document.cookie,
    document.documentElement.outerHTML,
    window.passwordLink,
    said.map(({ mock }) => mock.calls.map(String)),
  ]);
  expect(left).not.toContain(KEY);
  expect(left).not.toContain(PASSWORD);
});
