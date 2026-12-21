import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { memo, Profiler, useState, type ReactNode } from "react";

import { AccountRow } from "@/components/workspace/connections/account-row";
import { ReconnectCards } from "@/components/workspace/connections/reconnect-cards";
import {
  ServiceBlockCards,
  ServiceLeftOutNotice,
  ServiceNoticeMessages,
} from "@/components/workspace/connections/service-notices";
import type {
  Connection,
  Connections,
  ServiceView,
} from "@/core/connections/types";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";
import type { Locale } from "@/core/i18n/locale";

import {
  exampleService,
  sampleCategories,
} from "../../../../fixtures/connection-catalogue";

const mock = rs.hoisted(() => ({
  id: "ana",
  role: "user",
  load: rs.fn(),
  start: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: mock.id, system_role: mock.role } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: null,
    providerLabel: null,
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  signIn: mock.start,
  checkConnection: rs.fn(),
  saveKey: rs.fn(),
  disconnect: rs.fn(),
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));

const ADMIN_EN =
  "An administrator changes that policy in the Sample Suite console.";
const BLOCK_ADMIN_EN =
  "An administrator can allow this in the Sample Suite console, under Security and App access.";
const sampleMail = exampleService("sample-mail");
const connected: Connection = {
  state: "connected",
  state_reason: null,
  account_label: "pat",
  connected_at: "2026-01-03T00:00:00Z",
  connected_by: "ana",
  agent_count: 0,
  can_cancel_at_service: false,
  method: "sign-in",
};
const catalog = (rows: ServiceView[]): Connections => ({
  services: rows,
  catalogue: "ready",
  categories: sampleCategories,
  reason: null,
  sign_in: true,
  administrator: mock.role === "admin",
  returned: null,
  return_address: "https://work.example/api/connections/callback",
});

function mount(children: ReactNode, locale: Locale = "en-US") {
  setLocaleInCookie(locale);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <I18nProvider initialLocale={locale} productName="Workbench">
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </I18nProvider>,
  );
}

const leftOut = (lines: [string, string][]) => ({
  type: "tool",
  id: "t-" + lines.map(([en]) => en).join(),
  artifact: {
    service_notice: {
      kind: "left_out",
      service_id: "sample-mail",
      vendor: "Sample Suite",
      lines: lines.map(([en, zh]) => ({ en, zh })),
      admin: {
        en: ADMIN_EN,
        zh: "管理员可在 Sample Suite 控制台中更改该策略。",
      },
    },
  },
});
const blocked = {
  type: "tool",
  id: "t-block",
  artifact: {
    service_notice: {
      kind: "blocked",
      service_id: "sample-mail",
      vendor: "Sample Suite",
      lines: [],
      admin: {
        en: BLOCK_ADMIN_EN,
        zh: "管理员可在 Sample Suite 控制台的 Security 与 App access 中允许此操作。",
      },
    },
  },
};
const POLICY: [string, string] = [
  "Sample Suite held back 2 messages under a company policy.",
  "Sample Suite 按公司策略保留了 2 封邮件，未提供。",
];
const FLAGGED: [string, string] = [
  "Messages Sample Suite flagged as unwanted and held back: 3.",
  "被 Sample Suite 标为不需要而保留、未提供的邮件：3 封。",
];

function inThread(messages: unknown[], answerId: string) {
  return (
    <ServiceNoticeMessages messages={messages}>
      <ServiceLeftOutNotice answerId={answerId} />
    </ServiceNoticeMessages>
  );
}

beforeEach(() => {
  mock.id = "ana";
  mock.role = "user";
  mock.load.mockReset();
  mock.start.mockReset();
  mock.load.mockResolvedValue(catalog([sampleMail]));
});
afterEach(cleanup);

describe("held-back items", () => {
  it.each([
    ["en-US", [POLICY], [POLICY[0], "Ask an administrator if you need them."]],
    [
      "en-US",
      [POLICY, FLAGGED],
      [POLICY[0], FLAGGED[0], "Ask an administrator if you need them."],
    ],
    ["zh-CN", [POLICY], [POLICY[1], "如需查看，请联系管理员。"]],
  ] as const)(
    "a member reads each reason's line and the request to ask (%s)",
    async (locale, lines, expected) => {
      const messages = [
        { type: "human", id: "h" },
        leftOut([...lines]),
        { type: "ai", id: "answer" },
      ];
      let view!: ReturnType<typeof mount>;
      await act(async () => {
        view = mount(inThread(messages, "answer"), locale);
      });
      await screen.findByText(expected.at(-1)!);
      const shown = [
        ...view.container.querySelectorAll("[data-service-notice=left_out] p"),
      ].map((line) => line.textContent);
      expect(shown).toEqual([...expected]);
      expect(view.container.textContent).not.toContain("console");
    },
  );

  it("an administrator reads the pack's sentence instead", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(catalog([sampleMail]));
    const view = mount(
      inThread(
        [
          { type: "human", id: "h" },
          leftOut([POLICY]),
          { type: "ai", id: "a" },
        ],
        "a",
      ),
    );
    await screen.findByText(ADMIN_EN);
    const shown = [
      ...view.container.querySelectorAll("[data-service-notice=left_out] p"),
    ].map((line) => line.textContent);
    expect(shown).toEqual([POLICY[0], ADMIN_EN]);
    expect(view.container.textContent).not.toContain("Ask an administrator");
  });

  it("is absent outside a message list, as in a shared copy", () => {
    const view = mount(<ServiceLeftOutNotice answerId="a" />);
    expect(view.container.textContent).toBe("");
  });

  it("leaves the answers alone while the list's messages carry no notice", () => {
    // A list hands down a new array on every update (a restored side chat
    // refreshes its history); answers without notices must not re-render.
    const commits = rs.fn();
    const Answer = memo(function Answer() {
      return (
        <Profiler id="answer" onRender={commits}>
          <ServiceLeftOutNotice answerId="a" />
        </Profiler>
      );
    });
    const plain = () => [
      { type: "human", id: "h" },
      { type: "ai", id: "a", content: "Hello." },
    ];
    let refresh: () => void = () => undefined;
    function List() {
      const [messages, setMessages] = useState<unknown[]>(plain);
      refresh = () => setMessages(plain());
      return (
        <ServiceNoticeMessages messages={messages}>
          <Answer />
        </ServiceNoticeMessages>
      );
    }
    mount(<List />);
    for (let update = 0; update < 3; update++) act(() => refresh());
    expect(commits).toHaveBeenCalledTimes(1);
  });
});

describe("a block card", () => {
  it("labels the card and wraps an unbroken vendor name", async () => {
    const vendor = "a".repeat(140);
    const notice = { ...blocked.artifact.service_notice, vendor };
    mount(
      <ServiceBlockCards
        messages={[{ ...blocked, artifact: { service_notice: notice } }]}
      />,
    );
    const card = await screen.findByRole("complementary", {
      name: "Blocked at " + vendor,
    });
    expect(card.classList.contains("wrap-anywhere")).toBe(true);
  });

  it("withholds the closing sentence if the role check fails", async () => {
    mock.role = "admin";
    mock.load.mockRejectedValue(new TypeError("offline"));
    await act(async () => {
      mount(<ServiceBlockCards messages={[blocked]} />);
    });
    expect(mock.load).toHaveBeenCalled();
    expect(screen.getByText("Blocked at Sample Suite")).toBeTruthy();
    expect(screen.queryByText(BLOCK_ADMIN_EN)).toBeNull();
    expect(screen.queryByText(/Ask an administrator/)).toBeNull();
  });

  it("selects both administrator endings in Chinese", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(catalog([sampleMail]));
    const omitted = leftOut([POLICY]);
    mount(
      <>
        <ServiceBlockCards messages={[blocked]} />
        {inThread([omitted, { type: "ai", id: "a" }], "a")}
      </>,
      "zh-CN",
    );
    for (const message of [blocked, omitted]) {
      await screen.findByText(message.artifact.service_notice.admin.zh);
    }
    expect(screen.queryByText(/请联系管理员/)).toBeNull();
  });

  it.each([
    [
      "en-US",
      "Blocked at Sample Suite",
      "Your company's Sample Suite administrator does not let Workbench do this, so nothing was done.",
      "Ask an administrator if you need it.",
    ],
    [
      "zh-CN",
      "已被 Sample Suite 阻止",
      "贵公司的 Sample Suite 管理员不允许 Workbench 执行此操作，因此未执行任何操作。",
      "如需此操作，请联系管理员。",
    ],
  ] as const)(
    "tells a member who blocked it and never carries the admin sentence (%s)",
    async (locale, title, body, last) => {
      const view = mount(<ServiceBlockCards messages={[blocked]} />, locale);
      expect(await screen.findByText(title)).toBeDefined();
      expect(screen.getByText(body)).toBeDefined();
      expect(screen.getByText(last)).toBeDefined();
      expect(view.container.innerHTML).not.toContain("console");
    },
  );

  it("an administrator reads the pack's sentence", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(catalog([sampleMail]));
    const view = mount(<ServiceBlockCards messages={[blocked]} />);
    expect(await screen.findByText(BLOCK_ADMIN_EN)).toBeDefined();
    expect(view.container.textContent).not.toContain("Ask an administrator");
  });
});

describe("what a person chose to always allow", () => {
  const sheet = { close: () => undefined, opener: { current: null } };
  const own = (row: ServiceView, locale: Locale = "en-US") =>
    mount(
      <AccountRow
        row={{ ...row, personal: connected }}
        scope="personal"
        reason={null}
        admin={false}
        person={(id) => id ?? ""}
        notify={() => undefined}
        sheet={sheet}
      />,
      locale,
    );

  it.each([
    [
      "en-US",
      "What you chose to always allow at Sample Suite is kept there for 90 days. To see it or take it back, open console.example.com/approvals and choose Permissions.",
      "What you chose to always allow stays at Sample Suite until you remove it at console.example.com/approvals, or for 90 days.",
      "Disconnect",
    ],
    [
      "zh-CN",
      "你在 Sample Suite 选择的“始终允许”会在那里保留 90 天。如需查看或撤销，请打开 console.example.com/approvals 并选择 Permissions。",
      "你选择的“始终允许”会保留在 Sample Suite，直到你在 console.example.com/approvals 将其删除，或保留 90 天。",
      "断开连接",
    ],
  ] as const)(
    "the own window and disconnect question say where it is kept (%s)",
    async (locale, window, disconnect, button) => {
      const view = own(sampleMail, locale);
      const link = screen.getByRole("link", {
        name:
          locale === "zh-CN"
            ? "console.example.com/approvals（在新标签页中打开）"
            : "console.example.com/approvals (opens in a new tab)",
      });
      expect(link.textContent).toBe("console.example.com/approvals");
      expect(link.classList.contains("text-primary")).toBe(true);
      expect(link.getAttribute("target")).toBe("_blank");
      expect(link.getAttribute("href")).toBe(
        "https://console.example.com/approvals",
      );
      expect(link.closest("p")!.textContent).toBe(window);
      fireEvent.click(screen.getByRole("button", { name: button }));
      const dialog = await screen.findByRole("dialog");
      expect(
        [...dialog.querySelectorAll("p")].map((p) => p.textContent),
      ).toContain(disconnect);
      view.unmount();
    },
  );

  it("says nothing where the pack names no address", async () => {
    const view = own({ ...sampleMail, approvals_address: null });
    expect(view.container.textContent).not.toContain("always allow");
    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    expect((await screen.findByRole("dialog")).textContent).not.toContain(
      "always allow",
    );
  });

  it("omits both Chinese approval notes without a destination", async () => {
    const view = own({ ...sampleMail, approvals_address: null }, "zh-CN");
    const close = await screen.findByRole("button", { name: "断开连接" });
    expect(view.container.textContent).not.toContain("始终允许");
    fireEvent.click(close);
    expect((await screen.findByRole("dialog")).textContent).not.toContain(
      "始终允许",
    );
  });
});

describe("the company connect question", () => {
  const RELEASED =
    "Every synth whose owner switches it on acts as this account, also when nobody is watching. Nothing asks anyone before it acts.";
  const ACTS =
    "Every synth whose owner switches it on acts as this account, also when nobody is watching.";
  const ASKS =
    "Sample Suite may ask whoever asked to approve an action first, such as sending mail, each time. When nobody is watching, such an action is not done.";

  async function question(row: ServiceView, locale: Locale = "en-US") {
    mock.role = "admin";
    mount(
      <AccountRow
        row={row}
        scope="company"
        reason={null}
        admin
        person={(id) => id ?? ""}
        notify={() => undefined}
      />,
      locale,
    );
    fireEvent.click(
      await screen.findByRole("button", {
        name: locale === "zh-CN" ? "为公司连接" : "Connect for the company",
      }),
    );
    return [...(await screen.findByRole("dialog")).querySelectorAll("p")].map(
      (p) => p.textContent,
    );
  }

  it("says the vendor may ask first where the pack names an address", async () => {
    const lines = await question(sampleMail);
    expect(lines.slice(1, 3)).toEqual([ACTS, ASKS]);
    expect(lines.join(" ")).not.toContain("Nothing asks anyone");
  });

  it("explains service approval in the Chinese confirmation", async () => {
    const lines = await question(sampleMail, "zh-CN");
    expect(lines.slice(1, 3)).toEqual([
      "所有者为其开启此连接的每个 Synth 都会以此账号行事，即使无人在场也是如此。",
      "Sample Suite 可能会要求提出请求的人先批准某项操作，例如发送邮件，每次都会询问。无人在场时，此类操作不会执行。",
    ]);
    expect(lines.join("")).not.toContain("行动前不会征求任何人的同意");
  });

  it("keeps the released sentence without one", async () => {
    const lines = await question({ ...sampleMail, approvals_address: null });
    expect(lines).toContain(RELEASED);
  });

  it("keeps the Chinese warning without an approvals page", async () => {
    const lines = await question(
      { ...sampleMail, approvals_address: null },
      "zh-CN",
    );
    expect(lines.join("")).toContain("行动前不会征求任何人的同意。");
    expect(lines.join("")).not.toContain("每次都会询问");
  });

  it("leaves the conversation's reconnect card as released", async () => {
    mock.role = "admin";
    mock.load.mockResolvedValue(
      catalog([
        {
          ...sampleMail,
          company: {
            ...connected,
            state: "needs-reconnect",
            state_reason: "token-refused",
          },
        },
      ]),
    );
    mount(
      <ReconnectCards
        cards={[
          {
            kind: "reconnect",
            scope: "company",
            owner_user_id: null,
            service_id: "sample-mail",
            service_name: "Sample Mail",
          },
        ]}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(RELEASED)).toBeDefined();
    expect(dialog.textContent).not.toContain("may ask whoever asked");
  });
});
