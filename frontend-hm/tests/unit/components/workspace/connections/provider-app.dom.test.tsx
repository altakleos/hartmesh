import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({
  load: rs.fn(),
  switch: rs.fn(),
  saveClient: rs.fn(),
  removeClient: rs.fn(),
  chooseApp: rs.fn(),
  allowPrivateAccounts: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useFeatures: () => ({ data: false }),
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  switchService: mock.switch,
  saveClient: mock.saveClient,
  removeClient: mock.removeClient,
  chooseApp: mock.chooseApp,
  allowPrivateAccounts: mock.allowPrivateAccounts,
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { InstanceApiError } from "@/core/agent-instances/api";
import type { ProviderApp, ServiceView } from "@/core/connections/types";

import {
  adminService,
  answer,
  appService,
} from "../../../../fixtures/connection-rows";

import { leaveList, mount, openList, pageTitle, readRow } from "./support";

beforeEach(() => Object.values(mock).forEach((call) => call.mockReset()));
afterEach(cleanup);

const FAILED = "Could not save the change. Try again.";
const both = "Sample Calendar and Sample Mail";
/** Both services of the client, as every answer has them. */
const pair = (
  app: Partial<ProviderApp> = {},
  changes: Partial<ServiceView> = {},
) => [
  appService("sample-mail", 5, app, changes),
  appService("sample-calendar", 3, app, changes),
];
const holds = (rows: ServiceView[]) =>
  mock.load.mockResolvedValue(answer(rows));

async function open(rows: ServiceView[], zh = false) {
  holds(rows);
  const client = await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
  const list = await openList(zh ? "服务" : "Services");
  return { client, list };
}
const link = (list: HTMLElement, label: string, zh = false) =>
  within(list).getByRole("button", {
    name: `${label}${zh ? "：" : ": "}Sample Mail`,
    hidden: true,
  });
const dialogs = () => screen.queryAllByRole("dialog");
/** The window over the list, or the question over that. */
const window_ = (name: string) => screen.findByRole("dialog", { name });
async function openWindow(list: HTMLElement, label: string, name: string) {
  fireEvent.click(link(list, label));
  return window_(name);
}
const press = (inside: HTMLElement, name: string) =>
  fireEvent.click(within(inside).getByRole("button", { name }));
const texts = (inside: HTMLElement) =>
  [...inside.querySelectorAll("p")].map((p) => p.textContent);
const has = (inside: HTMLElement, name: string) =>
  within(inside).queryByRole("button", { name }) !== null;
const never = () => new Promise<never>(() => undefined);
const told = (list: HTMLElement) =>
  within(list).getAllByRole("status", { hidden: true })[0]!.textContent;
const closedAtLink = async (list: HTMLElement, label: string) => {
  await waitFor(() => expect(dialogs()).toEqual([]));
  await waitFor(() => expect(document.activeElement).toBe(link(list, label)));
};

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  describe(`what stands in the list and the window, Chinese ${zh}`, () => {
    const details = say("Details", "详情");
    const name = say(both, "Sample Calendar和Sample Mail");

    it("needs no set-up with the provider's app", async () => {
      const { list } = await open(pair(), zh);
      expect(readRow(list, "Sample Mail")).toEqual({
        mark: "",
        state: say("5 connected", "已连接 5 个"),
        links: [[details, details + say(": ", "：") + "Sample Mail"]],
        on: "true",
        under: [],
      });
      fireEvent.click(link(list, details, zh));
      const window = await window_(name);
      expect(texts(window)).toEqual([
        say(
          "Ready to use. People just sign in with Sample Suite.",
          "可以使用。大家只需使用 Sample Suite 登录。",
        ),
        say("Private Sample Suite accounts", "私人 Sample Suite 账号"),
        say("Only work accounts can connect.", "只有工作账号可以连接。"),
      ]);
      const help = within(window).getByRole("button", {
        name: say("Trouble signing in?", "登录遇到问题？"),
      });
      expect(help.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(help);
      expect(help.getAttribute("aria-expanded")).toBe("true");
      expect(texts(window).at(-1)).toBe(
        say(
          "Your Sample Suite administrator can allow Workbench under Apps. Set it to Trusted.",
          "Sample Suite 管理员可在 Apps 中允许 Workbench，并设为 Trusted。",
        ),
      );
      expect(window.querySelector("strong")?.textContent).toBe("Trusted");
      expect(
        has(
          window,
          say(
            "Use your own Sample Suite app instead",
            "改用自己的 Sample Suite 应用",
          ),
        ),
      ).toBe(true);
    });

    it.each([
      [
        "stopped",
        "New sign-ins are stopped for now.",
        "目前暂停新的登录。",
        "Whoever is connected stays connected. Ask Example when it comes back.",
        "已连接的人保持连接。请向 Example 询问何时恢复。",
      ],
      [
        "ended",
        "Nobody can use it right now.",
        "目前无人可以使用。",
        "Not available right now. Every connection is kept. Ask Example when it comes back.",
        "目前不可用。所有连接都会保留。请向 Example 询问何时恢复。",
      ],
    ] as const)("warns while it is %s", async (state, en, cn, more, mehr) => {
      const off = appService(
        "sample-calendar",
        3,
        { state },
        { status: "off" },
      );
      const { list } = await open([pair({ state })[0]!, off], zh);
      expect(readRow(list, "Sample Mail").under).toEqual([
        say(`${en} Open "Details".`, `${cn}请打开“详情”。`),
      ]);
      expect(readRow(list, "Sample Calendar").under).toEqual([]);
      fireEvent.click(link(list, details, zh));
      const window = await window_(name);
      expect(texts(window)).toHaveLength(1);
      expect(texts(window)[0]).toContain(say(more, mehr));
      expect(within(window).queryByRole("switch")).toBeNull();
      expect(
        [...window.querySelectorAll("form button")].map((b) => b.textContent),
      ).toEqual([
        say(
          "Use your own Sample Suite app instead",
          "改用自己的 Sample Suite 应用",
        ),
      ]);
    });

    it.each([
      [
        0,
        "Nobody uses your old Sample Suite app any more.",
        "已经没有人使用旧的 Sample Suite 应用。",
        "Nobody uses it any more.",
        "已经没有人使用它。",
      ],
      [
        1,
        "1 connection still uses your old Sample Suite app.",
        "仍有 1 个连接在使用旧的 Sample Suite 应用。",
        "1 connection still uses it. It stops within about an hour, and its person signs in again.",
        "仍有 1 个连接在使用它。它会在约一小时内停止，使用者需要重新登录。",
      ],
      [
        8,
        "8 connections still use your old Sample Suite app.",
        "仍有 8 个连接在使用旧的 Sample Suite 应用。",
        "8 connections still use it. They stop within about an hour, and each person signs in again.",
        "仍有 8 个连接在使用它。它们会在约一小时内停止，每个人需要重新登录。",
      ],
    ])(
      "says how many use a kept old app: %d",
      async (n, en, cn, ask, frage) => {
        const { list } = await open(
          pair({ own_app: true, own_connections: n }),
          zh,
        );
        fireEvent.click(link(list, details, zh));
        const window = await window_(name);
        expect(texts(window)).toContain(say(en, cn));
        expect(
          has(
            window,
            say(
              "Use your own Sample Suite app instead",
              "改用自己的 Sample Suite 应用",
            ),
          ),
        ).toBe(false);
        press(window, say("Remove the old app", "移除旧应用"));
        const question = await window_(
          say(
            "Remove your old Sample Suite app?",
            "移除旧的 Sample Suite 应用？",
          ),
        );
        expect(texts(question)).toEqual([say(ask, frage)]);
      },
    );

    it.each([
      [
        1,
        "1 private Sample Suite account is connected. It stops working at once. It is kept: allowing private accounts again brings it back.",
        "已连接 1 个私人 Sample Suite 账号。它会立即停止工作。连接会保留：重新允许私人账号后即可恢复。",
      ],
      [
        2,
        "2 private Sample Suite accounts are connected. They stop working at once. They are kept: allowing private accounts again brings them back.",
        "已连接 2 个私人 Sample Suite 账号。它们会立即停止工作。连接会保留：重新允许私人账号后即可恢复。",
      ],
    ])("asks before %d private accounts stop", async (number, en, cn) => {
      const { list } = await open(
        pair({
          private_accounts: { allowed: true, number, by: null, at: null },
        }),
        zh,
      );
      fireEvent.click(link(list, details, zh));
      const window = await window_(name);
      expect(texts(window)).toContain(
        say(
          "Any Sample Suite account can connect.",
          "任何 Sample Suite 账号都可以连接。",
        ),
      );
      fireEvent.click(within(window).getByRole("switch"));
      const question = await window_(
        say("Allow only work accounts?", "只允许工作账号？"),
      );
      expect(texts(question)).toEqual([say(en, cn)]);
      expect(
        has(question, say("Allow only work accounts", "只允许工作账号")),
      ).toBe(true);
      expect(mock.allowPrivateAccounts).not.toHaveBeenCalled();
    });

    it("offers the simpler way above the steps of an own app", async () => {
      const { list } = await open(
        pair({ in_use: "own", own_connections: 4, tested: false }),
        zh,
      );
      const change = say("Change setup", "更改设置");
      expect(readRow(list, "Sample Mail").links[0]![0]).toBe(change);
      fireEvent.click(link(list, change, zh));
      const form = await screen.findByRole("dialog");
      expect(texts(form).slice(0, 2)).toEqual([
        say("There is a simpler way", "有更简单的方式"),
        say(
          "People just sign in with Sample Suite. Everyone stays connected.",
          "大家只需使用 Sample Suite 登录。所有人保持连接。",
        ),
      ]);
      within(form).getByText(say("Not tested yet", "尚未测试"));
      expect(within(form).queryByRole("switch")).toBeNull();
    });
  });
}

it("says 'Not tested yet' in Details, and leaves out what the pack does not have", async () => {
  const { list } = await open(
    pair({ tested: false, trouble: null, private_accounts: undefined }),
  );
  const window = await openWindow(list, "Details", both);
  within(window).getByText("Not tested yet");
  expect(within(window).queryByRole("switch")).toBeNull();
  expect(has(window, "Trouble signing in?")).toBe(false);
});

it.each([
  ["nobody is connected", { own_connections: 0 }, true],
  ["the provider's app is stopped", { state: "stopped" as const }, false],
])("where %s", async (_, app, card) => {
  const { list } = await open(pair({ in_use: "own", ...app }));
  const form = await openWindow(list, "Change setup", `Set up ${both}`);
  expect(form.textContent.includes("There is a simpler way")).toBe(card);
  expect(form.textContent).not.toContain("Everyone stays connected");
  expect(readRow(list, "Sample Mail").under).toEqual([]);
});

it("names what has ended on the row Services", async () => {
  mock.load.mockResolvedValue(
    answer([
      appService("sample-mail", 5, { state: "ended" }),
      appService("sample-calendar", 3, { state: "ended" }, { status: "off" }),
    ]),
  );
  await mount(<ConnectionsSettingsPage title={pageTitle} />);
  const entry = await screen.findByRole("button", { name: "Services" });
  expect(
    document.getElementById(entry.getAttribute("aria-describedby")!)!
      .textContent,
  ).toBe("To check: Sample Mail");
});

describe("switching to the provider's app", () => {
  const own = pair({ in_use: "own", own_connections: 8 });
  const simple = pair({ own_app: true, own_connections: 8 });
  const start = async () => {
    const { list, client } = await open(own);
    const form = await openWindow(list, "Change setup", `Set up ${both}`);
    const button = within(form).getByRole("button", { name: "Switch" });
    button.focus();
    return { list, client, form, button };
  };

  it("waits, then says it on the list, with the focus on the link", async () => {
    const { list, form, button } = await start();
    let done!: (value: unknown) => void;
    mock.chooseApp.mockReturnValue(new Promise((resolve) => (done = resolve)));
    fireEvent.click(button);
    await waitFor(() => expect(button.textContent).toBe("Switching…"));
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(document.activeElement).toBe(button);
    // The button of the form does not say that it works.
    within(form).getByRole("button", { name: "Save" });
    fireEvent.click(button);
    expect(mock.chooseApp).toHaveBeenCalledTimes(1);
    expect(mock.chooseApp.mock.calls[0]!.slice(0, 2)).toEqual([
      "sample-suite",
      "provider",
    ]);
    // The list cannot be read again; the answer says enough.
    mock.load.mockImplementation(never);
    await act(async () => done({ app: simple[0]!.setup!.app }));
    await closedAtLink(list, "Details");
    expect(told(list)).toBe("Done. People now just sign in with Sample Suite.");
    for (const name of ["Sample Mail", "Sample Calendar"])
      expect(readRow(list, name).links[0]![0]).toBe("Details");
  });

  it.each([
    [
      "sign-in-unreachable",
      "Signing in to Sample Suite does not work right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Example.",
    ],
    [
      "sign-in-stopped",
      "Signing in to Sample Suite isn't available right now. Ask Example.",
    ],
    [
      "app-not-offered",
      "Signing in to Sample Suite isn't available right now. Ask Example.",
    ],
    [undefined, FAILED],
  ])("says a refusal in the card: %s", async (reason, sentence) => {
    const { list, form, button } = await start();
    mock.chooseApp.mockImplementation(async () => {
      // The list says it too, and would take the card away.
      if (reason === "sign-in-stopped")
        holds(pair({ in_use: "own", own_connections: 8, state: "stopped" }));
      if (reason === "app-not-offered") holds([adminService("sample-mail", 5)]);
      throw new InstanceApiError(409, "", reason);
    });
    fireEvent.click(button);
    const alert = await within(form).findByRole("alert");
    await act(async () => undefined);
    expect(alert.textContent).toBe(sentence);
    expect(alert.isConnected).toBe(true);
    expect(alert.parentElement).toBe(button.parentElement);
    expect(document.activeElement).toBe(button);
    expect(readRow(list, "Sample Mail").links[0]![0]).toBe("Change setup");
  });

  it("shows the wait of a second try while the list still says stopped", async () => {
    const { list, form, button } = await start();
    mock.chooseApp.mockImplementationOnce(async () => {
      holds(pair({ in_use: "own", own_connections: 8, state: "stopped" }));
      throw new InstanceApiError(409, "", "sign-in-stopped");
    });
    fireEvent.click(button);
    await within(form).findByRole("alert");
    let done!: (value: unknown) => void;
    mock.chooseApp.mockReturnValue(new Promise((resolve) => (done = resolve)));
    fireEvent.click(button);
    await waitFor(() => expect(button.textContent).toBe("Switching…"));
    expect(button.isConnected).toBe(true);
    expect(document.activeElement).toBe(button);
    holds(simple);
    await act(async () => done({ app: simple[0]!.setup!.app }));
    await closedAtLink(list, "Details");
  });

  it("says that it is done where only the answer was lost, or somebody else was first", async () => {
    const { list, button } = await start();
    mock.chooseApp.mockImplementation(async () => {
      holds(simple);
      throw new Error("lost");
    });
    fireEvent.click(button);
    await closedAtLink(list, "Details");
    expect(told(list)).toBe("Done. People now just sign in with Sample Suite.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps a typed secret when somebody else switches meanwhile", async () => {
    const { client, form } = await start();
    const secret =
      within(form).getByLabelText<HTMLInputElement>("Client secret");
    fireEvent.change(secret, { target: { value: "test-only" } });
    holds(simple);
    await act(() => client.invalidateQueries());
    await waitFor(() => expect(has(form, "Switch")).toBe(false));
    expect(secret.isConnected).toBe(true);
    expect(secret.value).toBe("test-only");
  });
});

describe("using an app of one's own instead", () => {
  const start = async () => {
    const { list } = await open(pair());
    const window = await openWindow(list, "Details", both);
    press(window, "Use your own Sample Suite app instead");
    const form = await window_(`Set up ${both}`);
    return { list, form };
  };
  const fill = (form: HTMLElement) => {
    fireEvent.change(within(form).getByLabelText("Client ID"), {
      target: { value: "new-id" },
    });
    fireEvent.change(within(form).getByLabelText("Client secret"), {
      target: { value: "test-only" },
    });
  };
  const own = pair({ in_use: "own" }).map((row) => ({
    ...row,
    setup: { ...row.setup!, client_id: "new-id" },
  }));

  it("shows the steps in the same window, and the way back", async () => {
    const { list, form } = await start();
    const title = within(form).getByRole("heading");
    await waitFor(() => expect(document.activeElement).toBe(title));
    expect(dialogs()).toHaveLength(1);
    expect(has(form, "Remove setup")).toBe(false);
    expect(form.textContent).toContain("Stored encrypted.");
    press(form, "Back to the simple way");
    const window = await window_(both);
    expect(window).toBe(form);
    await waitFor(() => expect(document.activeElement).toBe(title));
    press(window, "Done");
    await closedAtLink(list, "Details");
    expect(mock.saveClient).not.toHaveBeenCalled();
  });

  it("changes nothing when it is abandoned", async () => {
    const { list, form } = await start();
    fill(form);
    press(form, "Cancel");
    await closedAtLink(list, "Details");
    const again = await openWindow(list, "Details", both);
    press(again, "Use your own Sample Suite app instead");
    expect(
      (await screen.findByLabelText<HTMLInputElement>("Client ID")).value,
    ).toBe("");
    expect(mock.saveClient).not.toHaveBeenCalled();
  });

  it("puts the own app in use when it is saved", async () => {
    const { list, form } = await start();
    fill(form);
    mock.saveClient.mockImplementation(async () => {
      mock.load.mockImplementation(never);
      return {
        client_id: "new-id",
        set_by: "default",
        set_at: "2026-12-04T12:00:00Z",
      };
    });
    press(form, "Save");
    await closedAtLink(list, "Change setup");
    expect(told(list)).toBe(`Saved. People can now connect ${both}.`);
    const again = await openWindow(list, "Change setup", `Set up ${both}`);
    expect(has(again, "Switch")).toBe(true);
    expect(has(again, "Remove setup")).toBe(true);
  });

  it("stays with what was typed when it is refused, and closes when only the answer was lost", async () => {
    const { list, form } = await start();
    fill(form);
    mock.saveClient.mockRejectedValue(new Error("lost"));
    press(form, "Save");
    await within(form).findByRole("alert");
    expect(
      within(form).getByLabelText<HTMLInputElement>("Client secret").value,
    ).toBe("test-only");
    mock.saveClient.mockImplementation(async () => {
      holds(own);
      throw new Error("lost");
    });
    press(form, "Save");
    await closedAtLink(list, "Change setup");
    expect(told(list)).toBe(`Saved. People can now connect ${both}.`);
  });
});

describe("removing the company's app", () => {
  const start = async () => {
    const { list, client } = await open(
      pair({ own_app: true, own_connections: 8 }),
    );
    const window = await openWindow(list, "Details", both);
    press(window, "Remove the old app");
    const question = await window_("Remove your old Sample Suite app?");
    return { list, client, window, question };
  };
  const REMOVED = "Your old Sample Suite app is removed.";
  const BACK =
    "People sign in with your own Sample Suite app again, so it was not removed.";

  it("comes back to its link when it is cancelled", async () => {
    const { window, question } = await start();
    press(question, "Cancel");
    await waitFor(() => expect(question.isConnected).toBe(false));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(window).getByRole("button", { name: "Remove the old app" }),
      ),
    );
    expect(mock.removeClient).not.toHaveBeenCalled();
  });

  // Nobody could sign in again then, as the question says they would.
  it.each(["stopped", "ended"] as const)(
    "is not offered while the provider's app is %s, and comes back with it",
    async (state) => {
      const { client, window, question } = await start();
      const become = async (next: ProviderApp["state"]) => {
        holds(pair({ state: next, own_app: true, own_connections: 8 }));
        await act(() => client.invalidateQueries());
      };
      await become(state);
      await waitFor(() => expect(question.isConnected).toBe(false));
      expect(has(window, "Remove the old app")).toBe(false);
      expect(has(window, "Use your old Sample Suite app again")).toBe(true);
      await waitFor(() =>
        expect(document.activeElement).toBe(
          within(window).getByRole("heading", { name: both }),
        ),
      );
      await become("open");
      await waitFor(() => expect(has(window, "Remove the old app")).toBe(true));
      expect(dialogs()).toEqual([window]);
      expect(mock.removeClient).not.toHaveBeenCalled();
    },
  );

  it("removes only a kept one, and says so on the list", async () => {
    const { list, question } = await start();
    mock.removeClient.mockImplementation(async () => {
      mock.load.mockImplementation(never);
    });
    press(question, "Remove");
    await closedAtLink(list, "Details");
    expect(told(list)).toBe(REMOVED);
    const [key, , kept] = mock.removeClient.mock.calls[0]!;
    expect([key, kept]).toEqual(["sample-suite", true]);
    const window = await openWindow(list, "Details", both);
    expect(has(window, "Use your own Sample Suite app instead")).toBe(true);
    expect(has(window, "Remove the old app")).toBe(false);
  });

  it("stays with a refusal, and is done when only the answer was lost", async () => {
    const { list, question } = await start();
    mock.removeClient.mockRejectedValue(new Error("lost"));
    press(question, "Remove");
    expect((await within(question).findByRole("alert")).textContent).toBe(
      FAILED,
    );
    mock.removeClient.mockImplementation(async () => {
      holds(pair());
      throw new Error("lost");
    });
    press(question, "Remove");
    await closedAtLink(list, "Details");
    expect(told(list)).toBe(REMOVED);
  });

  it("is not removed when somebody else took it back into use", async () => {
    const { list, question } = await start();
    mock.removeClient.mockImplementation(async () => {
      holds(pair({ in_use: "own", own_connections: 8 }));
      throw new InstanceApiError(409, "", "app-in-use");
    });
    press(question, "Remove");
    await closedAtLink(list, "Change setup");
    expect(readRow(list, "Sample Mail").under).toEqual([BACK]);
  });

  it("asks the same of an own app in use, and people go on with the provider's", async () => {
    const { list } = await open(pair({ in_use: "own", own_connections: 1 }));
    const form = await openWindow(list, "Change setup", `Set up ${both}`);
    press(form, "Remove setup");
    const question = await window_("Remove your old Sample Suite app?");
    expect(texts(question)).toEqual([
      "1 connection still uses it. It stops within about an hour, and its person signs in again. After that, people just sign in with Sample Suite.",
    ]);
    mock.removeClient.mockImplementation(async () => {
      mock.load.mockImplementation(never);
    });
    press(question, "Remove");
    await closedAtLink(list, "Details");
    expect(told(list)).toBe(REMOVED);
    // It is in use, so the server must not refuse it for that.
    expect(mock.removeClient.mock.calls[0]![2]).toBe(false);
  });

  it("is over when the old app is back in use, also after another act was refused", async () => {
    const { list, client } = await open(
      pair({ own_app: true, own_connections: 8 }),
    );
    const window = await openWindow(list, "Details", both);
    mock.allowPrivateAccounts.mockRejectedValue(new Error("lost"));
    fireEvent.click(within(window).getByRole("switch"));
    await within(window).findByRole("alert");
    press(window, "Remove the old app");
    await window_("Remove your old Sample Suite app?");
    holds(pair({ in_use: "own", own_connections: 8 }));
    await act(() => client.invalidateQueries());
    await closedAtLink(list, "Change setup");
    expect(told(list)).toBe(BACK);
    expect(mock.removeClient).not.toHaveBeenCalled();
  });

  it("asks the server for what the question was about when it opened", async () => {
    const { list, client } = await open(
      pair({ in_use: "own", own_connections: 1 }),
    );
    const form = await openWindow(list, "Change setup", `Set up ${both}`);
    press(form, "Remove setup");
    const question = await window_("Remove your old Sample Suite app?");
    holds(pair({ own_app: true, own_connections: 1 }));
    await act(() => client.invalidateQueries());
    await waitFor(() =>
      expect(form.textContent).toContain("Back to the simple way"),
    );
    mock.removeClient.mockImplementation(async () => holds(pair()));
    press(question, "Remove");
    await closedAtLink(list, "Details");
    expect(mock.removeClient.mock.calls[0]![2]).toBe(false);
  });

  it("says in Details that it failed when the provider's app stops meanwhile", async () => {
    const { window, question } = await start();
    mock.removeClient.mockImplementation(async () => {
      holds(pair({ state: "stopped", own_app: true, own_connections: 8 }));
      throw new Error("lost");
    });
    press(question, "Remove");
    await waitFor(() => expect(question.isConnected).toBe(false));
    expect((await within(window).findByRole("alert")).textContent).toBe(FAILED);
  });

  it("says that it failed when the answer has no such app any more", async () => {
    const { list } = await open(pair({ in_use: "own", own_connections: 1 }));
    const form = await openWindow(list, "Change setup", `Set up ${both}`);
    press(form, "Remove setup");
    const question = await window_("Remove your old Sample Suite app?");
    mock.removeClient.mockImplementation(async () => {
      holds(
        pair({ in_use: "own" }).map((row) => ({
          ...row,
          setup: { ...row.setup!, app: undefined },
        })),
      );
      throw new Error("lost");
    });
    press(question, "Remove");
    await waitFor(() => expect(question.isConnected).toBe(false));
    expect((await within(form).findByRole("alert")).textContent).toBe(FAILED);
  });

  it("says that nobody can connect where the provider's app is not open", async () => {
    const { list } = await open(pair({ in_use: "own", state: "stopped" }));
    const form = await openWindow(list, "Change setup", `Set up ${both}`);
    press(form, "Remove setup");
    const question = await window_(`Remove the setup of ${both}?`);
    expect(texts(question)[0]).toMatch(/^Nobody can connect/);
  });
});

describe("the old app, while the provider's is stopped", () => {
  const start = async () => {
    const { list } = await open(pair({ state: "stopped", own_app: true }));
    const window = await openWindow(list, "Details", both);
    const button = within(window).getByRole("button", {
      name: "Use your old Sample Suite app again",
    });
    button.focus();
    expect(has(window, "Use your own Sample Suite app instead")).toBe(false);
    return { list, window, button };
  };
  const AGAIN = "Done. People sign in with your own Sample Suite app again.";

  it("comes back with one press", async () => {
    const { list, button } = await start();
    mock.chooseApp.mockImplementation(async () => {
      mock.load.mockImplementation(never);
      return { app: pair({ in_use: "own", state: "stopped" })[0]!.setup!.app };
    });
    fireEvent.click(button);
    await closedAtLink(list, "Change setup");
    expect(told(list)).toBe(AGAIN);
    expect(mock.chooseApp.mock.calls[0]![1]).toBe("own");
    expect(readRow(list, "Sample Mail").under).toEqual([]);
  });

  it("says a refusal, and is done when only the answer was lost", async () => {
    const { list, window, button } = await start();
    mock.chooseApp.mockRejectedValue(new Error("lost"));
    fireEvent.click(button);
    expect((await within(window).findByRole("alert")).textContent).toBe(FAILED);
    expect(document.activeElement).toBe(button);
    mock.chooseApp.mockImplementation(async () => {
      holds(pair({ in_use: "own", state: "stopped" }));
      throw new Error("lost");
    });
    fireEvent.click(button);
    await closedAtLink(list, "Change setup");
    expect(told(list)).toBe(AGAIN);
  });
});

describe("the old app, when it is not there or back in use", () => {
  const start = async (state: ProviderApp["state"]) => {
    const { list, client } = await open(pair({ state, own_app: true }));
    const window = await openWindow(list, "Details", both);
    return { list, client, window };
  };
  const AGAIN = "Use your old Sample Suite app again";

  it("keeps the refusal when somebody removed it", async () => {
    const { window } = await start("stopped");
    mock.chooseApp.mockImplementation(async () => {
      holds(pair({ state: "stopped" }));
      throw new InstanceApiError(409, "", "setup-needed");
    });
    press(window, AGAIN);
    await waitFor(() => expect(has(window, AGAIN)).toBe(false));
    expect(within(window).getByRole("alert").textContent).toBe(FAILED);
  });

  it("no longer names the service as one to check, and reads anew what chats may offer", async () => {
    const { list, client, window } = await start("ended");
    const features = ["features", "default", "admin"];
    client.setQueryData(features, {});
    mock.chooseApp.mockImplementation(async () => {
      mock.load.mockImplementation(never);
      return { app: pair({ in_use: "own", state: "ended" })[0]!.setup!.app };
    });
    press(window, AGAIN);
    await closedAtLink(list, "Change setup");
    expect(client.getQueryState(features)?.isInvalidated).toBe(true);
    await leaveList();
    const entry = await screen.findByRole("button", { name: "Services" });
    expect(
      document.getElementById(entry.getAttribute("aria-describedby")!)!
        .textContent,
    ).not.toContain("To check");
  });
});

it.each(["stopped", "ended"] as const)(
  "says 'Not tested yet' in Details also while it is %s",
  async (state) => {
    const { list } = await open(pair({ state, tested: false }));
    const window = await openWindow(list, "Details", both);
    within(window).getByText("Not tested yet");
  },
);

describe("the switch for private accounts", () => {
  const accounts = (allowed: boolean, number = 0) =>
    pair({ private_accounts: { allowed, number, by: null, at: null } });
  const start = async (allowed: boolean, number = 0) => {
    const { list, client } = await open(accounts(allowed, number));
    const window = await openWindow(list, "Details", both);
    const flip = within(window).getByRole("switch", {
      name: "Private Sample Suite accounts",
    });
    return { list, client, window, flip };
  };
  const checked = (flip: HTMLElement) => flip.getAttribute("aria-checked");

  it("moves without a question while none is connected, and keeps the focus", async () => {
    const { flip, window } = await start(false);
    let done!: (value: unknown) => void;
    mock.allowPrivateAccounts.mockReturnValue(
      new Promise((resolve) => (done = resolve)),
    );
    mock.load.mockImplementation(never);
    fireEvent.click(flip);
    await waitFor(() =>
      expect(flip.getAttribute("aria-disabled")).toBe("true"),
    );
    fireEvent.click(flip);
    expect(mock.allowPrivateAccounts).toHaveBeenCalledTimes(1);
    expect(checked(flip)).toBe("false");
    await act(async () =>
      done({
        private_accounts: { allowed: true, number: 0, by: "default", at: null },
      }),
    );
    await waitFor(() => expect(checked(flip)).toBe("true"));
    expect(texts(window)).toContain("Any Sample Suite account can connect.");
    expect(document.activeElement).toBe(flip);
    mock.allowPrivateAccounts.mockResolvedValue({
      private_accounts: { allowed: false, number: 0, by: "default", at: null },
    });
    fireEvent.click(flip);
    await waitFor(() => expect(checked(flip)).toBe("false"));
    expect(dialogs()).toHaveLength(1);
    expect(document.activeElement).toBe(flip);
  });

  it("stays where it is with a refusal, which goes once the list has the change", async () => {
    const { flip, window, client } = await start(false);
    mock.allowPrivateAccounts.mockRejectedValue(new Error("lost"));
    fireEvent.click(flip);
    expect((await within(window).findByRole("alert")).textContent).toBe(FAILED);
    expect(checked(flip)).toBe("false");
    expect(document.activeElement).toBe(flip);
    holds(accounts(true));
    await act(() => client.invalidateQueries());
    await waitFor(() => expect(checked(flip)).toBe("true"));
    await waitFor(() => expect(within(window).queryByRole("alert")).toBeNull());
  });

  it("does not say that signing in is stopped where the switch is gone", async () => {
    const { flip, window } = await start(false);
    mock.allowPrivateAccounts.mockRejectedValue(
      new InstanceApiError(409, "", "app-not-offered"),
    );
    fireEvent.click(flip);
    expect((await within(window).findByRole("alert")).textContent).toBe(FAILED);
  });

  it("asks while some are connected, and comes back to the switch", async () => {
    const { flip, window } = await start(true, 2);
    fireEvent.click(flip);
    let question = await window_("Allow only work accounts?");
    press(question, "Cancel");
    await waitFor(() => expect(question.isConnected).toBe(false));
    await waitFor(() => expect(document.activeElement).toBe(flip));
    expect(checked(flip)).toBe("true");
    fireEvent.click(flip);
    question = await window_("Allow only work accounts?");
    mock.allowPrivateAccounts.mockRejectedValueOnce(new Error("lost"));
    press(question, "Allow only work accounts");
    expect((await within(question).findByRole("alert")).textContent).toBe(
      FAILED,
    );
    // The window behind does not say it a second time.
    expect(within(window).queryByRole("alert", { hidden: true })).toBeNull();
    mock.allowPrivateAccounts.mockImplementation(async () => {
      holds(accounts(false, 2));
      throw new Error("lost");
    });
    press(question, "Allow only work accounts");
    await waitFor(() => expect(question.isConnected).toBe(false));
    await waitFor(() => expect(checked(flip)).toBe("false"));
    expect(document.activeElement).toBe(flip);
    expect(within(window).queryByRole("alert")).toBeNull();
  });
});

it("closes Details when somebody else takes the own app back into use", async () => {
  const { list, client } = await open(pair({ own_app: true }));
  await openWindow(list, "Details", both);
  holds(pair({ in_use: "own" }));
  await act(() => client.invalidateQueries());
  await closedAtLink(list, "Change setup");
});
