import {
  afterAll,
  afterEach,
  beforeEach,
  expect,
  rs,
  test,
} from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({ role: "user", leave: rs.fn() }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "kim",
      system_role: mock.role,
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useAgentInstances: () => ({ connections: true, start: true }),
  useBranding: () => ({
    providerName: "Example Hosting",
    providerLabel: "Example Hosting",
    supportURL: null,
  }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
// Nobody leaves the test's page: what is about to be opened is looked at.
rs.mock("@/core/threads/kept-draft", () => ({
  leaving: async () => {
    mock.leave();
    return false;
  },
}));

import type { CardUploads } from "@/components/workspace/instances/job-files";
import {
  ServiceReturn,
  ServiceRows,
  useServiceNeeds,
  type ServiceNeed,
} from "@/components/workspace/instances/job-services";
import {
  getSettingsDialogSnapshot,
  setSettingsDialogOpen,
  syncSettingsLocation,
} from "@/components/workspace/settings/settings-dialog-store";
import {
  cardReturnKey,
  tellCard,
  type CardReturn,
  type NeededService,
  type NeededState,
} from "@/core/agent-instances/needed-services";
import type { SynthView } from "@/core/agent-instances/synths";

/** No file of the card is under way. */
const uploads: CardUploads = {
  failed: false,
  underWay: [],
  refused: [],
  arrived: [],
  rows: () => [],
  add: () => undefined,
  retry: () => undefined,
  remove: () => undefined,
};

import { choiceWords } from "../../../../fixtures/service-choice";
import { SYNTH_ID, synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const need: ServiceNeed = {
  service: "sample-mail",
  with: { en: "It reads new orders.", zh: "它读取新订单。" },
  without: { en: "Without it, paste them.", zh: "没有它时，请粘贴。" },
};
const service = (changes: Partial<NeededService> = {}): NeededService => ({
  service_id: "sample-mail",
  name: "Sample Mail",
  vendor: "Sample Works",
  picture: null,
  glyph: "mail",
  state: "in-use",
  reason: null,
  account_label: "kim@example.test",
  choice: null,
  choices: null,
  limited: false,
  limit_note: null,
  provider_app: false,
  ...changes,
});

let rows: NeededService[];
let reading: Promise<unknown> | undefined;
let readFails: boolean;
let write: (path: string, init: RequestInit) => Promise<Response | void>;
const answer = (status: number, body?: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status });
const sent = rs.spyOn(globalThis, "fetch");
afterAll(() => sent.mockRestore());
const writes = () =>
  sent.mock.calls
    .filter(([, init]) => init?.method)
    .map(([path, init]) => [
      init!.method,
      (path as string).replace(/^.*\/api\//, ""),
      init!.body ? JSON.parse(init!.body as string) : undefined,
    ]);
beforeEach(() => {
  mock.role = "user";
  mock.leave.mockReset();
  rows = [service()];
  reading = undefined;
  readFails = false;
  write = async () => undefined;
  window.history.replaceState(
    null,
    "",
    `/workspace/agents/${SYNTH_ID}/chats/one?welcome=1`,
  );
  syncSettingsLocation();
  sent.mockReset().mockImplementation(async (path, init) => {
    if (init?.method) return (await write(path as string, init)) ?? answer(204);
    await reading;
    return readFails ? answer(500, {}) : answer(200, { services: rows });
  });
});
afterEach(() => {
  setSettingsDialogOpen(false);
  cleanSynth();
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
});

function Card({ synth, needs }: { synth: SynthView; needs: ServiceNeed[] }) {
  const services = useServiceNeeds(synth, needs);
  const reader = { name: synth.name, isOwner: true, owner: null };
  return (
    <section aria-label="card" data-state={services.state}>
      <ul>
        <ServiceRows services={services} uploads={uploads} reader={reader} />
      </ul>
      <ServiceReturn services={services} />
    </section>
  );
}
const show = (
  sharing: "private" | "shared" = "private",
  locale: "en-US" | "zh-CN" = "en-US",
  needs = [need],
) => {
  const synth = synthView({ sharing });
  return renderSynth(<Card synth={synth} needs={needs} />, locale);
};
const state = () => screen.getByRole("region").dataset.state;
const row = () => screen.findByRole("listitem");
/** The words of the row, without its controls'. */
const said = async () =>
  Array.from((await row()).querySelectorAll("p"), (p) => p.textContent)
    .slice(1)
    .join(" | ");
const controls = async () =>
  Array.from(
    (await row()).querySelectorAll("button"),
    (button) => button.getAttribute("aria-label") ?? button.textContent,
  );

const COLLEAGUES =
  "Colleagues can't use your account, but Nova may tell them what it finds there.";
const table: [string, Partial<NeededService>, string, string[]][] = [
  [
    "in use",
    {},
    "It reads new orders. It uses kim@example.test, and only when you send it a message.",
    ["Let Nova use your Sample Mail"],
  ],
  [
    "in use, the account without a name",
    { account_label: null },
    "It reads new orders. It uses your account, and only when you send it a message.",
    ["Let Nova use your Sample Mail"],
  ],
  [
    "connected and off here",
    { state: "not-in-use" },
    "Your account kim@example.test is connected. Switch it on here to let Nova use it. It can do everything Sample Mail offers. Without it, paste them.",
    ["Let Nova use your Sample Mail"],
  ],
  [
    "to be signed in to again",
    { state: "needs-reconnect" },
    "Sample Mail stopped accepting this connection. Nothing uses it until you reconnect. Press Reconnect and sign in again.",
    ["Reconnect: Sample Mail"],
  ],
  [
    "not connected",
    { state: "not-connected", account_label: null },
    "It reads new orders. Without it, paste them.",
    ["Connect: Sample Mail"],
  ],
  [
    "for an administrator to see to",
    { state: "ask-administrator", account_label: null },
    "Not switched on at your company. Ask an administrator. Without it, paste them.",
    [],
  ],
];
test.each(table)("a service %s", async (_name, changes, words, buttons) => {
  rows = [service(changes)];
  show();
  expect(await said()).toBe(words);
  expect(await controls()).toEqual(buttons);
  expect(state()).toBe(
    (changes.state ?? "in-use") === "in-use" ? "given" : "missing",
  );
});

test("an administrator is offered to set up a service, and to connect one that is off", async () => {
  mock.role = "admin";
  rows = [service({ state: "set-up", account_label: null })];
  show();
  expect(await said()).toBe(
    "Not set up at your company yet. You do that once, for everybody. Without it, paste them.",
  );
  expect(await controls()).toEqual(["Set up: Sample Mail"]);
  cleanSynth();
  rows = [service({ state: "switched-off", account_label: null })];
  show();
  expect(await said()).toBe("It reads new orders. Without it, paste them.");
  expect(await controls()).toEqual(["Connect: Sample Mail"]);
  cleanSynth();
  rows = [service({ state: "switched-off" })];
  show();
  expect(await said()).toBe(
    "Nothing uses this connection while Sample Mail is switched off. Switch Sample Mail on under Services to use it again.",
  );
  expect(await controls()).toEqual(["Connect: Sample Mail"]);
});

test("signing in again, and a setup that broke, say why", async () => {
  for (const [role, changes, words] of [
    [
      "user",
      { state: "needs-reconnect", reason: "service-moved" },
      "Sample Mail changed where it is reached. Press Reconnect and sign in again.",
    ],
    [
      "user",
      { state: "needs-reconnect", reason: "client-replaced" },
      "The setup of Sample Mail on this installation was changed, so this connection must be made again. Press Reconnect and sign in again.",
    ],
    [
      "user",
      { state: "needs-reconnect", reason: "renewal-refused" },
      "Sample Mail stopped accepting this connection. Nothing uses it until you reconnect. Press Reconnect and sign in again.",
    ],
    [
      "admin",
      { state: "needs-reconnect", reason: "secret-unreadable" },
      "HartMesh cannot read this connection, because the setting that protects connections changed. If Example Hosting restores it, the connection works again without reconnecting; otherwise press Reconnect.",
    ],
    [
      "admin",
      { state: "set-up", reason: "setup-needed" },
      "Sample Mail is not set up right now. Press Set up or Change setup beside it under Services. Without it, paste them.",
    ],
    [
      "user",
      { state: "unavailable", reason: "setup-needed" },
      "Sample Mail is not set up for your company right now, so it cannot be connected. Ask an administrator to set it up, then connect it again. Without it, paste them.",
    ],
  ] as const) {
    mock.role = role;
    rows = [service(changes)];
    show();
    expect(await said()).toBe(words);
    cleanSynth();
  }
});

const reasons: [string, string, string][] = [
  ["connections-off", "Connections for synths", "Connections for synths"],
  [
    "not-available",
    "Connecting services is not available right now. Ask an administrator.",
    "Connecting services is not available on this installation. Ask Example Hosting to fix this.",
  ],
  [
    "sign-in-stopped",
    "Signing in to Sample Mail isn't available right now. Ask an administrator.",
    "Signing in to Sample Mail isn't available right now. Ask Example Hosting, or use your own Sample Works app",
  ],
  [
    "app-unavailable",
    "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask an administrator.",
    "It is kept. Ask Example Hosting, or use your own Sample Works app",
  ],
  [
    "private-not-allowed",
    "kim@example.test is a private Sample Works account, and your company allows only work accounts.",
    "To allow private accounts, open Details at Sample Mail under Services.",
  ],
  [
    "no-longer-offered",
    "Sample Mail is not available here right now, so nothing uses this connection.",
    "It is kept, and works again when Example Hosting restores Sample Mail.",
  ],
  [
    "secret-unreadable",
    "cannot read this connection on this installation right now",
    "cannot read this connection on this installation right now",
  ],
];
test.each(reasons)(
  "a service that is unavailable (%s) says why, and offers nothing",
  async (reason, member, admin) => {
    for (const [role, words] of [
      ["user", member],
      ["admin", admin],
    ] as const) {
      mock.role = role;
      rows = [service({ state: "unavailable", reason })];
      show();
      const text = await said();
      if (reason === "connections-off")
        expect(text).toMatch(
          /connections? .*synths?.*Without it, paste them\.$/i,
        );
      else expect(text).toContain(words);
      expect(text).toMatch(/Without it, paste them\.$/);
      expect(text).not.toMatch(/\{\w+\}/);
      expect(await controls()).toEqual([]);
      cleanSynth();
    }
  },
);

test("a switch with nothing to choose says that it gives everything, unless the provider limits it", async () => {
  const everything = "It can do everything Sample Mail offers.";
  for (const [changes, expected] of [
    [{}, true],
    [{ choices: choiceWords }, false],
    [{ limited: true }, false],
  ] as const) {
    rows = [service({ state: "not-in-use", ...changes })];
    show();
    expect((await said())?.includes(everything)).toBe(expected);
    cleanSynth();
  }
});

test("with a shared synth the two rows with a switch, and the question, say what colleagues hear", async () => {
  for (const here of ["in-use", "not-in-use"] as const) {
    rows = [service({ state: here })];
    show("shared");
    expect(await said()).toContain(COLLEAGUES);
    cleanSynth();
  }
  rows = [service({ state: "not-connected", account_label: null })];
  show("shared");
  expect(await said()).not.toContain(COLLEAGUES);
  fireEvent.click(await screen.findByRole("button", { name: /^Connect/ }));
  within(await screen.findByRole("dialog")).getByText(COLLEAGUES);
});

const COLLEAGUES_ZH =
  "同事无法使用你的账号，但 Nova 可能会把在其中看到的内容告诉他们。";
const EITHER = ["user", "admin"];
/** One entry to a case of the row: the server's answer, the roles tried, and what is shown. */
const everywhere: {
  changes: Partial<NeededService>;
  roles: string[];
  /** Set where sharing adds a second paragraph, about other people. */
  warns?: boolean;
  en: [string, string[]];
  zh: [string, string[]];
}[] = [
  {
    changes: { state: "in-use" },
    roles: EITHER,
    warns: true,
    en: [
      "It reads new orders. It uses kim@example.test, and only when you send it a message.",
      ["Let Nova use your Sample Mail"],
    ],
    zh: [
      "它读取新订单。它使用 kim@example.test，而且仅在你给它发消息时使用。",
      ["允许 Nova 使用你的 Sample Mail"],
    ],
  },
  {
    changes: { state: "not-in-use" },
    roles: EITHER,
    warns: true,
    en: [
      "Your account kim@example.test is connected. Switch it on here to let Nova use it. It can do everything Sample Mail offers. Without it, paste them.",
      ["Let Nova use your Sample Mail"],
    ],
    zh: [
      "你的账号 kim@example.test 已连接。在这里开启后，Nova 才能使用它。它可以使用 Sample Mail 提供的所有功能。没有它时，请粘贴。",
      ["允许 Nova 使用你的 Sample Mail"],
    ],
  },
  {
    changes: { state: "needs-reconnect" },
    roles: EITHER,
    en: [
      "Sample Mail stopped accepting this connection. Nothing uses it until you reconnect. Press Reconnect and sign in again.",
      ["Reconnect: Sample Mail"],
    ],
    zh: [
      "Sample Mail 不再接受此连接。在你重新连接之前，不会使用它。请点击“重新连接”并重新登录。",
      ["重新连接：Sample Mail"],
    ],
  },
  {
    changes: { state: "not-connected", account_label: null },
    roles: EITHER,
    en: [
      "It reads new orders. Without it, paste them.",
      ["Connect: Sample Mail"],
    ],
    zh: ["它读取新订单。没有它时，请粘贴。", ["连接：Sample Mail"]],
  },
  {
    changes: { state: "unavailable", reason: "app-unavailable" },
    roles: ["user"],
    en: [
      "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask an administrator. Without it, paste them.",
      [],
    ],
    zh: [
      "Sample Mail 目前不可用，因此不会使用此连接。连接会保留。请联系管理员。没有它时，请粘贴。",
      [],
    ],
  },
  {
    changes: { state: "unavailable", reason: "app-unavailable" },
    roles: ["admin"],
    en: [
      "Sample Mail isn't available right now, so nothing uses this connection. It is kept. Ask Example Hosting, or use your own Sample Works app: under Services, open Details. Without it, paste them.",
      [],
    ],
    zh: [
      "Sample Mail 目前不可用，因此不会使用此连接。连接会保留。请联系 Example Hosting，或使用自己的 Sample Works 应用：在“服务”中打开“详情”。没有它时，请粘贴。",
      [],
    ],
  },
  {
    changes: { state: "ask-administrator", account_label: null },
    roles: ["user"],
    en: [
      "Not switched on at your company. Ask an administrator. Without it, paste them.",
      [],
    ],
    zh: ["你的公司尚未开启此服务。请联系管理员。没有它时，请粘贴。", []],
  },
  {
    changes: { state: "set-up", account_label: null },
    roles: ["admin"],
    en: [
      "Not set up at your company yet. You do that once, for everybody. Without it, paste them.",
      ["Set up: Sample Mail"],
    ],
    zh: [
      "你的公司尚未设置此服务。只需为所有人设置一次。没有它时，请粘贴。",
      ["设置：Sample Mail"],
    ],
  },
  // Off for the company, as an administrator reads it: with an account and without.
  {
    changes: { state: "switched-off" },
    roles: ["admin"],
    en: [
      "Nothing uses this connection while Sample Mail is switched off. Switch Sample Mail on under Services to use it again.",
      ["Connect: Sample Mail"],
    ],
    zh: [
      "Sample Mail 关闭期间，不会使用此连接。在「服务」中重新开启 Sample Mail 后即可再次使用。",
      ["连接：Sample Mail"],
    ],
  },
  {
    changes: { state: "switched-off", account_label: null },
    roles: ["admin"],
    en: [
      "It reads new orders. Without it, paste them.",
      ["Connect: Sample Mail"],
    ],
    zh: ["它读取新订单。没有它时，请粘贴。", ["连接：Sample Mail"]],
  },
];
/** A state the server learns to answer needs a line here, or the types fail. */
const STATES: Record<NeededState, true> = {
  "in-use": true,
  "not-in-use": true,
  "needs-reconnect": true,
  "not-connected": true,
  "switched-off": true,
  "set-up": true,
  "ask-administrator": true,
  unavailable: true,
};
test("the table has a row for every state", () => {
  expect(new Set(everywhere.map((here) => here.changes.state))).toEqual(
    new Set(Object.keys(STATES)),
  );
});
test.each(
  everywhere.flatMap((here) =>
    here.roles.flatMap((role) =>
      (["private", "shared"] as const).map(
        (sharing) => [here.changes.state!, role, sharing, here] as const,
      ),
    ),
  ),
)(
  "row for %s, %s viewer, %s synth, English and Chinese",
  async (_state, role, sharing, here) => {
    mock.role = role;
    rows = [service(here.changes)];
    for (const [locale, warning] of [
      ["en-US", COLLEAGUES],
      ["zh-CN", COLLEAGUES_ZH],
    ] as const) {
      const [words, buttons] = locale === "en-US" ? here.en : here.zh;
      await act(async () => {
        show(sharing, locale);
      });
      expect(await said()).toBe(
        sharing === "shared" && here.warns ? `${words} | ${warning}` : words,
      );
      expect(await controls()).toEqual(buttons);
      cleanSynth();
    }
  },
);

test("each state has its Chinese words", async () => {
  const seen: string[] = [];
  for (const here of [
    "in-use",
    "not-in-use",
    "needs-reconnect",
    "not-connected",
    "switched-off",
    "set-up",
    "ask-administrator",
    "unavailable",
  ] as const) {
    rows = [service({ state: here, reason: "app-unavailable" })];
    await act(async () => {
      show("shared", "zh-CN");
    });
    const text = await said();
    expect(text).not.toMatch(/\{\w+\}|[a-z]+ [a-z]+ [a-z]+/);
    seen.push(text);
    cleanSynth();
  }
  expect(new Set(seen).size).toBe(8);
  expect(seen[0]).toBe(
    "它读取新订单。它使用 kim@example.test，而且仅在你给它发消息时使用。 | 同事无法使用你的账号，但 Nova 可能会把在其中看到的内容告诉他们。",
  );
});

test("a described synth brings no sentences of its own", async () => {
  rows = [service({ state: "not-connected" })];
  show("private", "en-US", [{ service: "sample-mail" }]);
  expect(await said()).toBe(
    "You mentioned it. Without it, paste or attach what it needs.",
  );
});

test("the card hears whether something is missing, and of nothing to show", async () => {
  let go!: () => void;
  reading = new Promise<void>((resolve) => (go = resolve));
  show();
  expect(state()).toBe("looking");
  expect(screen.queryByRole("listitem")).toBeNull();
  await act(async () => go());
  await waitFor(() => expect(state()).toBe("given"));
  cleanSynth();
  rows = [];
  show();
  await waitFor(() => expect(state()).toBe("none"));
  cleanSynth();
  sent.mockClear();
  show("private", "en-US", []);
  expect(state()).toBe("none");
  act(() => {
    window.dispatchEvent(
      Object.assign(new Event("pageshow"), { persisted: true }),
    );
  });
  expect(sent).not.toHaveBeenCalled();
});

test("services that cannot be read are said, and read again", async () => {
  readFails = true;
  show();
  await screen.findByText("Could not load the services this job needs.");
  expect(state()).toBe("missing");
  readFails = false;
  fireEvent.click(screen.getByRole("button"));
  await waitFor(() => expect(state()).toBe("given"));
});

test("the switch gives the account to this synth, takes it back, and keeps the focus", async () => {
  rows = [service({ state: "not-in-use" })];
  write = async (_path, init) => {
    rows = [
      service({ state: init.method === "PUT" ? "in-use" : "not-in-use" }),
    ];
  };
  show();
  const control = await screen.findByRole("switch");
  fireEvent.click(control);
  await waitFor(() => expect(state()).toBe("given"));
  expect(screen.getByRole("switch")).toBe(control);
  expect(document.activeElement).toBe(control);
  await waitFor(() =>
    expect(control.getAttribute("aria-disabled")).toBe("false"),
  );
  fireEvent.click(control);
  await waitFor(() => expect(state()).toBe("missing"));
  const path = `agent-instances/${SYNTH_ID}/my-connections/sample-mail`;
  expect(writes()).toEqual([
    ["PUT", path, undefined],
    ["DELETE", path, undefined],
  ]);
});

test("a refused switch says why, and a lost answer is settled by reading", async () => {
  rows = [service({ state: "not-in-use" })];
  write = async () => answer(409, { reason: "not-connected" });
  show();
  fireEvent.click(await screen.findByRole("switch"));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "There is no Sample Mail connection to change.",
  );
  write = async () => {
    rows = [service()];
    throw new TypeError("Failed to fetch");
  };
  fireEvent.click(screen.getByRole("switch"));
  await waitFor(() => expect(state()).toBe("given"));
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a row in use begins with the choice, which can be changed", async () => {
  rows = [service({ choice: "without", choices: choiceWords })];
  write = async () => {
    rows = [service({ choice: "with", choices: choiceWords })];
  };
  show();
  expect(await said()).toMatch(/^Look only\. It reads new orders\./);
  const link = screen.getByRole("button", {
    name: "Change what it may do: Sample Mail",
  });
  fireEvent.click(link);
  const window = await screen.findByRole("dialog", {
    name: "Sample Mail for Nova",
  });
  fireEvent.click(
    within(window).getByRole("radio", { name: "May also order" }),
  );
  fireEvent.click(within(window).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await said()).toMatch(/^May also order\./);
  expect(writes()).toEqual([
    [
      "PUT",
      `agent-instances/${SYNTH_ID}/my-connections/sample-mail/choice`,
      { choice: "with" },
    ],
  ]);
  cleanSynth();
  rows = [service({ state: "not-in-use", choice: null, choices: choiceWords })];
  show();
  await screen.findByRole("switch");
  expect(screen.queryByRole("button")).toBeNull();
});

async function question() {
  const opener = await screen.findByRole("button", {
    name: "Connect: Sample Mail",
  });
  fireEvent.click(opener);
  const window = await screen.findByRole("dialog", {
    name: "Connect Sample Mail",
  });
  return { opener, window };
}
const text = (window: HTMLElement) =>
  window.querySelector("form")!.textContent ?? "";

test("connecting asks first, and the sign-in then carries the synth", async () => {
  rows = [service({ state: "not-connected", account_label: null })];
  write = async () =>
    answer(200, { authorize_url: "https://sign-in.example.test/" });
  show();
  const { opener, window } = await question();
  expect(text(window)).toBe(
    "You will go to Sample Works to sign in and allow HartMesh to use your account. Then you come back here." +
      "Nova can then use your Sample Mail when you send it a message, and only then. You can switch it off in its settings.",
  );
  expect(writes()).toEqual([]);
  fireEvent.click(within(window).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(document.activeElement).toBe(opener);
  expect(writes()).toEqual([]);

  const again = await question();
  fireEvent.click(
    within(again.window).getByRole("button", {
      name: "Continue to Sample Works",
    }),
  );
  await waitFor(() => expect(mock.leave).toHaveBeenCalled());
  expect(writes()).toEqual([
    [
      "POST",
      "connections/sample-mail/sign-in",
      {
        scope: "personal",
        return_to: `/workspace/agents/${SYNTH_ID}/chats/one?welcome=1`,
        synth: SYNTH_ID,
      },
    ],
  ]);
});

test("the question asks how far the account may be used, and begins with less", async () => {
  rows = [service({ state: "not-connected", choices: choiceWords })];
  write = async () =>
    answer(200, { authorize_url: "https://sign-in.example.test/" });
  show();
  const { window } = await question();
  const radio = (name: string) =>
    within(window).getByRole<HTMLInputElement>("radio", { name });
  expect(radio("Look only").checked).toBe(true);
  expect(text(window)).toContain(
    'Sample Mail asks for everything at once. With "Look only", HartMesh gives Nova no way to do more. Your own chats still can.',
  );
  const go = () =>
    fireEvent.click(
      within(window).getByRole("button", { name: "Continue to Sample Works" }),
    );
  go();
  await waitFor(() => expect(mock.leave).toHaveBeenCalledTimes(1));
  await waitFor(() =>
    expect(
      within(window).getByRole<HTMLButtonElement>("button", {
        name: "Continue to Sample Works",
      }).disabled,
    ).toBe(false),
  );
  fireEvent.click(radio("May also order"));
  go();
  await waitFor(() => expect(mock.leave).toHaveBeenCalledTimes(2));
  expect(writes().map(([, , body]) => body.choice)).toEqual([
    "without",
    "with",
  ]);
});

test("only an administrator reads of the provider and of switching the service on", async () => {
  const provider =
    "Sample Works will name Example Hosting, the company that runs HartMesh for you.";
  const company =
    "As the administrator you also switch Sample Mail on for the company here";
  for (const [role, changes, expected] of [
    ["user", { provider_app: true }, [false, false]],
    ["admin", { provider_app: true }, [true, false]],
    ["admin", { state: "switched-off" as const }, [false, true]],
  ] as const) {
    mock.role = role;
    rows = [service({ state: "not-connected", ...changes })];
    show();
    const { window } = await question();
    expect([
      text(window).includes(provider),
      text(window).includes(company),
    ]).toEqual(expected);
    cleanSynth();
  }
});

test("the sign-in asks for the service to be switched on only where the question said so", async () => {
  mock.role = "admin";
  rows = [service({ state: "switched-off" })];
  write = async () =>
    answer(200, { authorize_url: "https://sign-in.example.test/" });
  show();
  const { window } = await question();
  fireEvent.click(
    within(window).getByRole("button", { name: "Continue to Sample Works" }),
  );
  await waitFor(() => expect(mock.leave).toHaveBeenCalled());
  expect(writes().map(([, , body]) => body.switch_on)).toEqual([true]);
});

test("a refused sign-in leaves the question open and says why", async () => {
  rows = [service({ state: "not-connected" })];
  write = async () => answer(409, { reason: "sign-in-stopped" });
  show();
  const { window } = await question();
  fireEvent.click(within(window).getByRole("button", { name: /^Continue/ }));
  expect((await within(window).findByRole("alert")).textContent).toBe(
    "Signing in to Sample Mail isn't available right now. Ask an administrator.",
  );
  expect(mock.leave).not.toHaveBeenCalled();
});

test("signing in again asks nothing and names no synth", async () => {
  rows = [service({ state: "needs-reconnect" })];
  write = async () =>
    answer(200, { authorize_url: "https://sign-in.example.test/" });
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: "Reconnect: Sample Mail" }),
  );
  await waitFor(() => expect(mock.leave).toHaveBeenCalled());
  expect(writes()[0]![2]).toEqual({
    scope: "personal",
    return_to: `/workspace/agents/${SYNTH_ID}/chats/one?welcome=1`,
  });
});

test("setting up opens the page of the services, and the row is read again after it", async () => {
  mock.role = "admin";
  rows = [service({ state: "set-up", account_label: null })];
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: "Set up: Sample Mail" }),
  );
  expect(getSettingsDialogSnapshot()).toMatchObject({
    open: true,
    section: "connections",
    app: "services",
  });
  rows = [service({ state: "not-connected", account_label: null })];
  act(() => {
    window.history.replaceState(null, "", window.location.pathname);
    syncSettingsLocation();
  });
  await screen.findByRole("button", { name: "Connect: Sample Mail" });
});

const line = (changes: Partial<CardReturn> = {}): CardReturn => ({
  service: "sample-mail",
  text: "Sample Mail was not connected.",
  connected: false,
  ...changes,
});
const status = () => screen.getByRole("status").textContent;

test("the line on return is taken by the card once, and told elsewhere without one", async () => {
  const elsewhere = rs.fn();
  const view = show();
  await row();
  act(() => tellCard(view.client, "kim", SYNTH_ID, line(), elsewhere, 60));
  await waitFor(() => expect(status()).toBe("Sample Mail was not connected."));
  expect(
    view.client.getQueryData(cardReturnKey("kim", SYNTH_ID)),
  ).toBeUndefined();
  await new Promise((resolve) => setTimeout(resolve, 90));
  expect(elsewhere).not.toHaveBeenCalled();
  tellCard(view.client, "kim", "b".repeat(32), line(), elsewhere, 20);
  await waitFor(() => expect(elsewhere).toHaveBeenCalledTimes(1));
});

test("the line comes into view, and is told again by a card that takes the place of this one", async () => {
  const shown = rs
    .spyOn(Element.prototype, "scrollIntoView")
    .mockImplementation(() => undefined);
  const elsewhere = rs.fn();
  const view = show();
  await row();
  expect(shown).not.toHaveBeenCalled();
  act(() => tellCard(view.client, "kim", SYNTH_ID, line(), elsewhere, 60));
  await waitFor(() => expect(status()).toBe("Sample Mail was not connected."));
  expect(shown.mock.contexts.at(-1)).toBe(screen.getByRole("status"));
  expect(document.activeElement).toBe(document.body);
  shown.mockRestore();
  // The page is laid out anew, and builds the card again.
  const synth = synthView({ sharing: "private" });
  view.show(<Card key="again" synth={synth} needs={[need]} />);
  await waitFor(() => expect(status()).toBe("Sample Mail was not connected."));
  // Turned back before that card has read the services, which takes its time.
  const wait = (time: number) =>
    new Promise<void>((resolve) => setTimeout(resolve, time));
  reading = wait(1300);
  view.show(<Card key="turned" synth={synth} needs={[need]} />);
  await wait(500);
  expect(status()).toBe("");
  view.show(<Card key="back" synth={synth} needs={[need]} />);
  await waitFor(() => expect(status()).toBe("Sample Mail was not connected."), {
    timeout: 2000,
  });
  view.show(null);
  await new Promise((resolve) => setTimeout(resolve, 3200));
  view.show(<Card key="later" synth={synth} needs={[need]} />);
  await row();
  await new Promise((resolve) => setTimeout(resolve, 200));
  expect(status()).toBe("");
  expect(elsewhere).not.toHaveBeenCalled();
});

test("a card without a row for the service leaves the line to others", async () => {
  for (const here of [[], [service({ service_id: "other" })]]) {
    rows = here;
    const elsewhere = rs.fn();
    const view = show();
    await waitFor(() => expect(state()).toBe("none"));
    act(() => tellCard(view.client, "kim", SYNTH_ID, line(), elsewhere, 60));
    await waitFor(() => expect(elsewhere).toHaveBeenCalledTimes(1));
    expect(status()).toBe("");
    cleanSynth();
  }
}, 15_000);

test("the line is not told from a list that could not be read again", async () => {
  const elsewhere = rs.fn();
  const view = show();
  await row();
  readFails = true;
  act(() => tellCard(view.client, "kim", SYNTH_ID, line(), elsewhere, 60));
  await waitFor(() => expect(elsewhere).toHaveBeenCalledTimes(1));
  expect(status()).toBe("");
});

test("the line follows what the server says now, and goes once that changes", async () => {
  const back = line({ connected: true, text: "not this one" });
  const elsewhere = rs.fn();
  // Read before the sign-in, switched on by it.
  rows = [service({ state: "not-connected", account_label: null })];
  write = async () => {
    rows = [service({ state: "not-in-use" })];
  };
  const view = show();
  await row();
  rows = [service()];
  act(() => tellCard(view.client, "kim", SYNTH_ID, back, elsewhere));
  await waitFor(() =>
    expect(status()).toBe(
      "Sample Mail is connected as kim@example.test. Nova can use it from your next message on.",
    ),
  );
  fireEvent.click(screen.getByRole("switch"));
  await waitFor(() => expect(state()).toBe("missing"));
  expect(status()).toBe("");
  write = async () => {
    rows = [service()];
  };
  fireEvent.click(screen.getByRole("switch"));
  await waitFor(() => expect(state()).toBe("given"));
  expect(status()).toBe("");
  cleanSynth();

  rows = [service({ state: "not-in-use", account_label: null })];
  const other = show();
  await row();
  act(() => tellCard(other.client, "kim", SYNTH_ID, back, elsewhere));
  await waitFor(() =>
    expect(status()).toBe(
      "Sample Mail is connected. It is not switched on for a synth.",
    ),
  );
  cleanSynth();

  rows = [service({ state: "unavailable", reason: "app-unavailable" })];
  const third = show();
  await row();
  act(() => tellCard(third.client, "kim", SYNTH_ID, back, elsewhere));
  await waitFor(() =>
    expect(status()).toBe("Sample Mail is connected as kim@example.test."),
  );
});

test("a refused, a cancelled and an interrupted sign-in read the row again", async () => {
  const first = service({ state: "not-connected", account_label: null });
  rows = [first];
  write = async () => {
    rows = [
      service({
        state: "unavailable",
        reason: "sign-in-stopped",
        account_label: null,
      }),
    ];
    return answer(409, { reason: "sign-in-stopped" });
  };
  show();
  const { window: open } = await question();
  fireEvent.click(within(open).getByRole("button", { name: /^Continue/ }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await said()).toBe(
    "Signing in to Sample Mail isn't available right now. Ask an administrator. Without it, paste them.",
  );
  await waitFor(async () => expect(document.activeElement).toBe(await row()));
  cleanSynth();

  rows = [first];
  show();
  const again = await question();
  rows = [service({ state: "not-in-use" })];
  fireEvent.click(within(again.window).getByRole("button", { name: "Cancel" }));
  await screen.findByRole("switch");
  cleanSynth();

  // Back in the browser, with the page as it was left.
  rows = [first];
  show();
  await row();
  rows = [service({ state: "not-in-use" })];
  act(() => {
    window.dispatchEvent(
      Object.assign(new Event("pageshow"), { persisted: true }),
    );
  });
  await screen.findByRole("switch");
  cleanSynth();

  rows = [service({ state: "needs-reconnect" })];
  write = async () => {
    rows = [service()];
    return answer(409, { reason: "sign-in-stopped" });
  };
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: "Reconnect: Sample Mail" }),
  );
  await waitFor(() => expect(state()).toBe("given"));
});

test("a service connected in another tab closes the question, with the focus on its switch", async () => {
  rows = [service({ state: "not-connected", account_label: null })];
  const { client } = show();
  await question();
  rows = [service({ state: "not-in-use" })];
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() =>
    expect(document.activeElement).toBe(screen.getByRole("switch")),
  );
  rows = [service({ state: "not-connected", account_label: null })];
  await act(() => client.invalidateQueries());
  await screen.findByRole("button", { name: "Connect: Sample Mail" });
  expect(screen.queryByRole("dialog")).toBeNull();
});
