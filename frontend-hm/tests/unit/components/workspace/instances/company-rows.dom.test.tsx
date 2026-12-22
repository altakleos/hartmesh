import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const account = rs.hoisted(() => ({ role: "user" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: account.role,
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id ? "Kim" : null),
}));
rs.mock("@/core/people/hooks", () => ({
  usePeople: () =>
    new Map([["kim", { person: { active: true, name: "Kim", email: "k" } }]]),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  request: rs.fn(),
}));

import { WorkspaceDialogHistory } from "@/components/ui/dialog-history";
import {
  ConnectionsReadOnly,
  OwnerConnections,
} from "@/components/workspace/instances/instance-connections";
import * as api from "@/core/agent-instances/api";
import type { ManagedConnection } from "@/core/agent-instances/connections";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { exampleService } from "../../../../fixtures/connection-catalogue";
import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const HOST = "mcp.parts.example";
const mail = exampleService("sample-mail");
/** A connection by address, as the server sends it to the synth's owner. */
const byAddress = (
  change: Partial<ManagedConnection> = {},
): ManagedConnection => ({
  id: "parts",
  name: "parts",
  host: HOST,
  service_name: null,
  service_id: null,
  picture: null,
  glyph: null,
  limited: false,
  limit_note: null,
  account_label: null,
  description: "Orders and deliveries",
  given: false,
  given_at: null,
  given_by: null,
  can_give: true,
  reason: null,
  ...change,
});
const service = (change: Partial<ManagedConnection> = {}): ManagedConnection =>
  byAddress({
    id: "mail",
    name: "sample-mail",
    host: "service.example",
    service_name: "Sample Mail",
    service_id: "sample-mail",
    glyph: mail.glyph,
    limited: true,
    limit_note: mail.limit_notes?.company ?? null,
    description: "Sample Mail (company) Read and draft messages.",
    service_description: mail.description,
    ...change,
  });
const GIVEN = {
  given: true,
  given_by: "kim",
  given_at: "2026-11-02T10:00:00Z",
};
/** Every reason the server gives, and whether it still lets the owner switch on. */
const REASONS = [
  ["switched-off", true],
  ["needs-reconnect", true],
  ["no-longer-offered", false],
  ["not-remote", false],
  ["not-available", false],
  ["per-person-credentials", false],
  ["per-request-credentials", false],
  ["agent-credential", false],
  ["long-running", false],
  ["ambiguous", false],
] as const;

let rows: unknown[];
let refuse: Error | undefined;
const writes = () =>
  rs
    .mocked(api.request)
    .mock.calls.filter(([, init]) => init?.method !== undefined)
    .map(([url, init]) => `${init!.method} ${url.split("/").at(-1)}`);
beforeEach(() => {
  account.role = "user";
  refuse = undefined;
  rows = [byAddress()];
  rs.mocked(api.request)
    .mockReset()
    .mockImplementation(async (url, init) => {
      if (!init?.method) return { connections: rows } as never;
      if (refuse) throw refuse;
      const give = init.method === "PUT";
      const id = url.split("/").at(-1);
      rows = (rows as ManagedConnection[]).map((row) =>
        row.id === id
          ? {
              ...row,
              given: give,
              given_by: give ? "owner-1" : null,
              given_at: give ? "2026-12-03T10:00:00Z" : null,
            }
          : row,
      );
      return undefined as never;
    });
});
afterEach(cleanSynth);

const row = async (name: string) =>
  (await screen.findByText(name, { selector: "li bdi" })).closest("li")!;
const text = (item: HTMLElement, said: string) =>
  within(item).getByText(said, { exact: true });
const after = (first: Element, second: Element) =>
  Boolean(
    first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING,
  );

for (const locale of ["en-US", "zh-CN"] as const) {
  const zh = locale === "zh-CN";
  const say = (en: string, cn: string) => (zh ? cn : en);
  const copy = (zh ? zhCN : enUS).agentInstances.connections;
  // The first Chinese screen suspends while its words are loaded.
  const show = () =>
    act(async () => {
      renderSynth(<OwnerConnections instance={synthView()} />, locale);
    });
  const sentence = (reason: (typeof REASONS)[number][0]) => {
    if (reason === "not-available") return copy.unsupported;
    if (reason === "agent-credential") return copy.credentialReserved;
    const said = copy.reasons[reason];
    return typeof said === "function" ? said("Nova") : said;
  };

  describe(`the company's connections for an owner, ${locale}`, () => {
    it("say who switched them on, and always where an address leads", async () => {
      rows = [
        service({ ...GIVEN, given_by: "owner-1" }),
        service({ id: "two", service_name: "Sample Two", ...GIVEN }),
        service({
          id: "three",
          service_name: "Sample Three",
          ...GIVEN,
          given_by: null,
        }),
        service({ id: "four", service_name: "Sample Four" }),
        byAddress(GIVEN),
        byAddress({ id: "stock", name: "stock" }),
      ];
      await show();
      const day = say("Nov 2, 2026", "2026年11月2日");
      const kim = say(`Switched on by Kim, ${day}`, `Kim 于 ${day} 开启`);
      const lines = [
        ["Sample Mail", say(`Switched on by you, ${day}`, `你 于 ${day} 开启`)],
        ["Sample Two", kim],
        ["Sample Three", say(`Switched on, ${day}`, `于 ${day} 开启`)],
        ["Sample Four", say("Switched off", "已关闭")],
        ["parts", `${HOST} · ${kim}`],
        ["stock", HOST],
      ] as const;
      for (const [name, line] of lines) {
        const item = await row(name);
        text(item, line);
        const control = within(item).getByRole("switch", { name });
        expect(control.getAttribute("aria-checked")).toBe(
          String(line !== HOST && line !== say("Switched off", "已关闭")),
        );
        expect(item.querySelector('[data-theme-part="tile"]')).not.toBeNull();
        expect(item.querySelector(".text-warn")).toBeNull();
        // Read when it is switched on.
        expect(item.textContent).not.toMatch(
          /Orders and deliveries|Read and draft/,
        );
      }
      expect(document.querySelector('[data-theme-part="card"]')).toBeNull();
      expect(document.body.textContent).not.toMatch(
        /An administrator controls where|管理员可以随时更改连接使用的服务和账号/,
      );
    });

    it.each(REASONS)(
      "say why one cannot be used: %s",
      async (reason, can_give) => {
        // The server also sends one that the page's own type does not name.
        const why = {
          reason: reason as ManagedConnection["reason"],
          can_give,
        };
        rows = [
          service(why),
          byAddress(why),
          service({ id: "on", service_name: "Sample On", ...why, ...GIVEN }),
          byAddress({ id: "stock", name: "stock", ...why, ...GIVEN }),
          byAddress({ id: "local", name: "local", host: "", ...why }),
        ];
        await show();
        const said = sentence(reason);
        // Switched off, it is the state. Switched on, somebody has to act.
        text(await row("Sample Mail"), said);
        text(await row("parts"), `${HOST} · ${said}`);
        text(await row("local"), said);
        for (const name of ["Sample Mail", "parts", "local"]) {
          const item = await row(name);
          expect(item.querySelector(".text-warn")).toBeNull();
          expect(
            within(item).getByRole<HTMLButtonElement>("switch").disabled,
          ).toBe(!can_give);
        }
        const by = copy.givenBy("Kim", say("Nov 2, 2026", "2026年11月2日"));
        for (const [name, line] of [
          ["Sample On", by],
          ["stock", `${HOST} · ${by}`],
        ] as const) {
          const item = await row(name);
          text(item, line);
          expect(text(item, said).closest(".text-warn")).not.toBeNull();
          // What is on can always be switched off.
          expect(
            within(item).getByRole<HTMLButtonElement>("switch").disabled,
          ).toBe(false);
        }
      },
    );

    it.each(["admin", "user"])(
      "are described before they are switched on, to an owner who is: %s",
      async (role) => {
        account.role = role;
        rows = [
          service({ account_label: "accounts@company.example" }),
          byAddress(),
        ];
        await show();
        const item = await row("Sample Mail");
        expect(item.textContent).not.toContain("accounts@company.example");
        fireEvent.click(within(item).getByRole("switch"));
        let dialog = screen.getByRole("dialog", {
          name: copy.giveTitle("Nova", "Sample Mail"),
        });
        const scope = () =>
          within(dialog).getByText(copy.giveScope("Nova"), { exact: true });
        // In the reader's words, not in those written for the model.
        expect(dialog.textContent).not.toContain("(company)");
        const top = [
          mail.description![zh ? "zh" : "en"],
          (zh ? mail.limit_notes!.company!.zh : mail.limit_notes!.company!.en)
            .replaceAll("{service}", "Sample Mail")
            .replaceAll("{product}", (zh ? zhCN : enUS).pages.appName),
        ];
        const told = say(
          "Company account: accounts@company.example",
          "公司账号：accounts@company.example",
        );
        if (role === "admin") top.push(told);
        else
          expect(dialog.textContent).not.toContain("accounts@company.example");
        for (const said of top)
          expect(after(text(dialog, said), scope())).toBe(true);
        fireEvent.click(
          within(dialog).getByRole("button", { name: say("Cancel", "取消") }),
        );
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

        fireEvent.click(within(await row("parts")).getByRole("switch"));
        dialog = screen.getByRole("dialog");
        expect(after(text(dialog, HOST), scope())).toBe(true);
        expect(after(text(dialog, "Orders and deliveries"), scope())).toBe(
          true,
        );
        expect(
          after(text(dialog, HOST), text(dialog, "Orders and deliveries")),
        ).toBe(true);
        // The rest of it is as before.
        for (const said of [
          copy.giveData("Nova"),
          copy.giveAccount,
          copy.brief("Nova"),
          copy.members(3, "Nova"),
        ])
          text(dialog, said);
        expect(writes()).toEqual([]);
      },
    );

    it.each(["admin", "user"])(
      "keep in Details what was asked and who switched them on, for an owner who is: %s",
      async (role) => {
        account.role = role;
        rows = [
          service({ account_label: "accounts@company.example", ...GIVEN }),
          byAddress({ ...GIVEN, reason: "switched-off" }),
          byAddress({ id: "stock", name: "stock" }),
        ];
        await show();
        const details = say("Details", "详情");
        // What is off is read in the question that switches it on.
        expect(
          within(await row("stock")).queryByRole("button", { name: /./ }),
        ).toBeNull();
        const link = within(await row("Sample Mail")).getByRole("button", {
          name: `${details}${say(": ", "：")}Sample Mail`,
        });
        expect(link.textContent).toBe(details);
        link.focus();
        fireEvent.click(link);
        let window = screen.getByRole("dialog", { name: "Sample Mail" });
        for (const said of [
          mail.description![zh ? "zh" : "en"],
          copy.giveScope("Nova"),
          copy.giveData("Nova"),
          copy.giveAccount,
          copy.brief("Nova"),
          copy.members(3, "Nova"),
          copy.givenBy("Kim", say("Nov 2, 2026", "2026年11月2日")),
        ])
          text(window, said);
        expect(window.textContent).not.toContain("(company)");
        expect(window.textContent).not.toContain("service.example");
        expect(window.textContent?.includes("accounts@company.example")).toBe(
          role === "admin",
        );
        // Done, and the cross that every window has.
        expect(
          within(window)
            .getAllByRole("button")
            .map((button) => button.textContent),
        ).toEqual([say("Done", "完成"), say("Close", "关闭")]);
        fireEvent.click(
          within(window).getByRole("button", { name: say("Done", "完成") }),
        );
        await waitFor(() => expect(window.isConnected).toBe(false));
        await waitFor(() => expect(document.activeElement).toBe(link));

        fireEvent.click(
          within(await row("parts")).getByRole("button", {
            name: `${details}${say(": ", "：")}parts`,
          }),
        );
        window = screen.getByRole("dialog", { name: "parts" });
        text(window, HOST);
        text(window, "Orders and deliveries");
        expect(writes()).toEqual([]);
      },
    );
  });
}

it("closes Details by Back, and where the connection was switched off elsewhere", async () => {
  rows = [byAddress(GIVEN)];
  const { client } = renderSynth(
    <WorkspaceDialogHistory>
      <OwnerConnections instance={synthView()} />
    </WorkspaceDialogHistory>,
  );
  const item = await row("parts");
  const link = within(item).getByRole("button", { name: "Details: parts" });
  link.focus();
  fireEvent.click(link);
  await screen.findByRole("dialog", { name: "parts" });
  act(() => window.history.back());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(link));

  fireEvent.click(link);
  await screen.findByRole("dialog", { name: "parts" });
  rows = [byAddress()];
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() =>
    expect(document.activeElement).toBe(within(item).getByRole("switch")),
  );
});

it.each<[string, ManagedConnection[]]>([
  ["has left the list", []],
  ["can no longer be switched", [byAddress({ can_give: false })]],
])(
  "keeps the focus on the page where the one in Details %s",
  async (_, next) => {
    rows = [byAddress(GIVEN)];
    const { client } = renderSynth(<OwnerConnections instance={synthView()} />);
    const link = within(await row("parts")).getByRole("button", {
      name: "Details: parts",
    });
    link.focus();
    fireEvent.click(link);
    await screen.findByRole("dialog", { name: "parts" });
    rows = next;
    await act(() => client.invalidateQueries());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByText(enUS.agentInstances.connections.intro("Nova")),
      ),
    );
  },
);

const copy = enUS.agentInstances.connections;
const owner = () => renderSynth(<OwnerConnections instance={synthView()} />);
const flip = async () => within(await row("parts")).getByRole("switch");

it("asks before switching on and not before switching off, and keeps the focus", async () => {
  owner();
  fireEvent.click(await flip());
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(async () => expect(document.activeElement).toBe(await flip()));
  fireEvent.click(await flip());
  fireEvent.click(screen.getByRole("button", { name: copy.give }));
  await within(await row("parts")).findByText(
    `${HOST} · Switched on by you, Dec 3, 2026`,
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(async () => expect(document.activeElement).toBe(await flip()));
  fireEvent.click(await flip());
  expect(screen.queryByRole("dialog")).toBeNull();
  await within(await row("parts")).findByText(HOST, { exact: true });
  expect(writes()).toEqual(["PUT parts", "DELETE parts"]);
  expect(document.activeElement).toBe(await flip());
});

it("says in its own row that a change could not be confirmed", async () => {
  rows = [byAddress(GIVEN), service()];
  refuse = new TypeError("Failed to fetch");
  owner();
  fireEvent.click(await flip());
  const refusal = await within(await row("parts")).findByRole("alert");
  expect(refusal.textContent).toBe(copy.writeFailed);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect((await flip()).getAttribute("aria-checked")).toBe("true");
  expect(document.activeElement).toBe(await flip());
  // Another act takes the sentence away.
  refuse = undefined;
  fireEvent.click(await flip());
  await waitFor(async () =>
    expect((await flip()).getAttribute("aria-checked")).toBe("false"),
  );
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each([
  [new TypeError("Failed to fetch"), copy.writeFailed],
  [
    new api.InstanceApiError(409, "Internal words", "lifecycle-pending"),
    enUS.synths.refusals["lifecycle-pending"].owner("Nova"),
  ],
])("says in its own row why it was not switched on", async (failure, said) => {
  rows = [service(), byAddress()];
  refuse = failure;
  owner();
  fireEvent.click(await flip());
  fireEvent.click(screen.getByRole("button", { name: copy.give }));
  const refusal = await within(await row("parts")).findByRole("alert");
  expect(refusal.textContent).toBe(said);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect((await flip()).getAttribute("aria-checked")).toBe("false");
  await waitFor(async () => expect(document.activeElement).toBe(await flip()));
});

it.each([true, false])(
  "says under the list that a connection is gone, others left: %s",
  async (left) => {
    rows = [byAddress(), ...(left ? [service()] : [])];
    owner();
    fireEvent.click(await flip());
    rs.mocked(api.request).mockImplementation(async (_, init) => {
      if (!init?.method)
        return { connections: left ? [service()] : [] } as never;
      throw new api.InstanceApiError(409, "Internal words", "removed");
    });
    fireEvent.click(screen.getByRole("button", { name: copy.give }));
    await waitFor(() =>
      expect(screen.queryByText("parts", { selector: "li bdi" })).toBeNull(),
    );
    const said = screen.getByRole("alert");
    expect(said.textContent).toBe(copy.writeFailed);
    expect(said.closest("li")).toBeNull();
    expect(
      after(
        left
          ? screen.getByText("Sample Mail", { selector: "li bdi" })
          : screen.getByText(copy.empty),
        said,
      ),
    ).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
    // Its switch is gone too, and the page itself says nothing to a reader.
    await waitFor(() => expect(document.activeElement).toBe(said));
  },
);

describe("the list after a change", () => {
  const give = async () => {
    fireEvent.click(await flip());
    fireEvent.click(screen.getByRole("button", { name: copy.give }));
  };
  /** From here on, the list is not read any more, and a write is refused or not. */
  const answer = (
    read: () => Promise<unknown>,
    write: () => Promise<unknown> = async () => undefined,
  ) =>
    rs
      .mocked(api.request)
      .mockImplementation(
        async (_, init) => (await (init?.method ? write() : read())) as never,
      );
  const failed = (status: number) => async () => {
    throw new api.InstanceApiError(status, "Internal words");
  };
  const endless = () => new Promise<never>(() => undefined);
  const above = async () => {
    const said = (
      await screen.findByText(copy.loadFailed, { exact: false })
    ).closest("[role=alert]")!;
    expect(after(said, screen.getByRole("list"))).toBe(true);
    within(said as HTMLElement).getByRole("button", {
      name: enUS.agentInstances.refresh,
    });
  };

  it.each([
    ["fails", failed(503), true],
    ["does not end", endless, false],
  ])("shows what was made when the next read %s", async (_, read, told) => {
    rows = [byAddress(), service()];
    owner();
    await flip();
    answer(read);
    await give();
    await waitFor(async () =>
      expect((await flip()).getAttribute("aria-checked")).toBe("true"),
    );
    // Who and when stands there without waiting for the server's own time.
    within(await row("parts")).getByText(
      new RegExp(`^${HOST.replaceAll(".", "\\.")} · Switched on by you, `),
    );
    await row("Sample Mail");
    if (told) await above();
    else expect(screen.queryByRole("alert")).toBeNull();
    // The next change does not wait for that read.
    fireEvent.click(await flip());
    await waitFor(async () =>
      expect((await flip()).getAttribute("aria-checked")).toBe("false"),
    );
    expect(writes()).toEqual(["PUT parts", "DELETE parts"]);
  });

  it("is not turned back by an older read that ends with the change", async () => {
    const old = { connections: [byAddress()] };
    const { client } = owner();
    await flip();
    let finish!: (read: unknown) => void;
    const late = new Promise((resolve) => (finish = resolve));
    const reads = [() => late];
    answer(
      () => (reads.shift() ?? failed(503))(),
      async () => finish(old),
    );
    act(() => void client.invalidateQueries());
    await give();
    await screen.findByText(copy.loadFailed, { exact: false });
    expect((await flip()).getAttribute("aria-checked")).toBe("true");
  });

  it.each([
    ["fails", failed(503), true],
    ["does not end", endless, false],
  ])(
    "keeps a refusal in its row when the next read %s",
    async (_, read, told) => {
      rows = [byAddress(), service()];
      owner();
      await flip();
      answer(read, failed(500));
      await give();
      const refusal = await within(await row("parts")).findByRole("alert");
      expect(refusal.textContent).toBe(copy.writeFailed);
      expect((await flip()).getAttribute("aria-checked")).toBe("false");
      await row("Sample Mail");
      if (told) await above();
      expect(screen.getAllByRole("alert")).toHaveLength(told ? 2 : 1);
      // It can be tried again at once.
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      fireEvent.click(await flip());
      screen.getByRole("dialog");
      expect(screen.queryByText(copy.writeFailed)).toBeNull();
    },
  );

  it.each([403, 404])(
    "is taken away when it may not be read any more: %s",
    async (status) => {
      rows = [byAddress(), service()];
      owner();
      await flip();
      answer(failed(status));
      await give();
      await screen.findByText(copy.loadFailed, { exact: false });
      expect(screen.queryByRole("listitem")).toBeNull();
      expect(screen.queryByText(copy.empty)).toBeNull();
      expect(document.body.textContent).not.toContain(HOST);
    },
  );
});

it("shows a person who does not own the synth only the names", async () => {
  rows = [
    { name: "parts", service_name: null },
    { name: "sample-mail", service_name: mail.name },
  ];
  renderSynth(
    <ConnectionsReadOnly
      instance={synthView({ access: "shared", owner_id: "kim" })}
    />,
  );
  await screen.findByText(
    enUS.synths.connections.companyReadOnly(
      "Nova",
      "Kim",
      `parts, ${mail.name}`,
    ),
  );
  expect(screen.queryByRole("switch")).toBeNull();
  expect(screen.queryByRole("listitem")).toBeNull();
});
