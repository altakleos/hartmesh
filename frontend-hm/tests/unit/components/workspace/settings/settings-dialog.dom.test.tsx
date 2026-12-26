import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

/**
 * What the settings dialog offers, and what the address of a page says that it
 * doesn't offer. `tests/e2e/technical-screens.spec.ts` has the same with a
 * server's answers that are slow, failed or missing.
 */
const presentation = rs.hoisted(() => ({
  administrator: false,
  technicalScreens: false,
  isLoading: false,
  unread: false,
  providerName: null as string | null,
  localSkillManagement: false,
  agentsKnown: true,
  features: undefined as Record<string, unknown> | undefined,
  // A new one for each test: what a page was told outlasts its dialogs.
  account: 0,
  refreshUser: rs.fn(() => Promise.resolve()),
}));

const features = rs.hoisted(() => ({
  refetch: rs.fn(() => Promise.resolve()),
}));

const channels = rs.hoisted(() => ({
  telegramKnown: false,
  connections: [] as { provider: string; status: string }[],
  accountsLoading: false,
  accountsError: null as Error | null,
  summary: undefined as string | undefined,
  error: null as Error | null,
  loading: false,
  enabled: false,
  providers: [] as { provider: string; enabled: boolean }[],
}));

rs.mock("@/core/features", () => ({
  useBranding: () => ({ providerName: presentation.providerName }),
  useWorkspacePresentation: () => presentation,
  useAgentInstances: () => ({
    known: presentation.agentsKnown,
    enabled: true,
  }),
}));

rs.mock("@/components/workspace/settings/account-settings-page", () => ({
  AccountSettingsPage: () => <p>Account settings</p>,
}));
rs.mock("@/components/workspace/settings/subagent-settings-page", () => ({
  SubagentSettingsPage: () => <p>Subagent settings</p>,
}));

rs.mock("@/components/workspace/settings/add-person-section", () => ({
  AddPersonSection: () => <p>Only the form</p>,
}));
rs.mock("@/components/workspace/settings/people/people-page", () => ({
  PeoplePage: ({ page }: { page?: string }) => <p>List, {page ?? "no page"}</p>,
}));

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: `reader-${presentation.account}`,
      system_role: presentation.administrator ? "admin" : "user",
    },
    refreshUser: presentation.refreshUser,
  }),
}));
rs.mock("@/core/notification/hooks", () => ({
  useNotification: () => ({}),
}));
rs.mock("@/components/workspace/use-attention", () => ({
  useAttention: () => ({ count: 0, bots: 0 }),
}));
rs.mock("@/components/workspace/settings/settings-row-values", () => ({
  useSettingsRowValues: () => ({ channels: channels.summary }),
}));
rs.mock("@/core/features/hooks", () => ({
  useCustomerAdministration: () => ({
    localSkillManagement: presentation.localSkillManagement,
  }),
  useTelegram: () => ({ known: channels.telegramKnown }),
  useFeatures: (select: (features: unknown) => unknown) => ({
    data: presentation.features && select(presentation.features),
  }),
  useRefreshFeatures: () => features.refetch,
}));

rs.mock("@/core/telegram-bots/hooks", () => ({
  useTelegramBots: () => ({}),
}));
rs.mock("@/core/channels/hooks", () => ({
  useStartingApps: () => ({ isStarting: () => false }),
  useChannelConnections: () => ({
    connections: channels.connections,
    isLoading: channels.accountsLoading,
    error: channels.accountsError,
  }),
  useChannelProviders: () => ({
    providers: channels.providers,
    enabled: channels.enabled,
    error: channels.error,
    isLoading: channels.loading,
  }),
}));

import { SettingsDialog } from "@/components/workspace/settings/settings-dialog";
import type { SettingsSectionId } from "@/components/workspace/settings/settings-sections";
import { I18nContext } from "@/core/i18n/context";
import { companySetupEn } from "@/core/i18n/locales/company-setup-en";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

const { sections } = enUS.settings;

function dialog(defaultSection?: SettingsSectionId, t = enUS) {
  return (
    <I18nContext.Provider
      value={{
        locale: t === enUS ? "en-US" : "zh-CN",
        setLocale: () => undefined,
        t,
      }}
    >
      <SettingsDialog open defaultSection={defaultSection} />
    </I18nContext.Provider>
  );
}

function renderDialog(defaultSection?: SettingsSectionId, t = enUS) {
  return render(dialog(defaultSection, t));
}

function tabNames() {
  return screen
    .getAllByRole("button")
    .map((button) => button.textContent?.trim())
    .filter(Boolean);
}

afterEach(() => {
  cleanup();
  presentation.account += 1;
  presentation.refreshUser.mockClear();
  Object.assign(presentation, {
    administrator: false,
    technicalScreens: false,
    isLoading: false,
    unread: false,
    providerName: null,
    localSkillManagement: false,
    agentsKnown: true,
    features: undefined,
  });
  channels.telegramKnown = false;
  channels.connections = [];
  channels.accountsLoading = false;
  channels.accountsError = null;
  channels.summary = undefined;
  channels.error = null;
  channels.loading = false;
  channels.enabled = false;
  channels.providers = [];
});

describe("SettingsDialog", () => {
  it("offers an administrator the technical screens last, only while they are on", () => {
    presentation.administrator = true;
    renderDialog();
    const off = tabNames();
    expect(off.at(-1)).toBe(sections.skills);
    cleanup();

    presentation.technicalScreens = true;
    renderDialog();
    expect(tabNames()).toEqual([
      ...off,
      sections.subagents,
      sections.customAgents,
    ]);
    cleanup();

    presentation.agentsKnown = false;
    renderDialog();
    expect(tabNames()).toEqual([...off, sections.subagents]);
  });

  it("names the channels section Telegram when nothing else is enabled", () => {
    channels.telegramKnown = true;
    renderDialog();
    expect(tabNames()).toContain(enUS.telegramBots.sectionLabel);
    cleanup();

    channels.enabled = true;
    channels.providers = [{ provider: "slack", enabled: true }];
    renderDialog();
    expect(tabNames()).toContain(sections.channels);
    cleanup();

    channels.telegramKnown = false;
    channels.providers = [];
    renderDialog();
    expect(tabNames()).toContain(sections.channels);
  });

  it("offers a colleague no page of the administrators", () => {
    renderDialog();

    const names = tabNames();
    for (const hidden of [
      sections.skills,
      sections.subagents,
      sections.customAgents,
      sections.people,
      sections.peopleList,
      enUS.aiModels.section,
    ]) {
      expect(names).not.toContain(hidden);
    }
    // What is a person's own stays theirs.
    for (const kept of [
      enUS.connections.section,
      sections.channels,
      sections.memory,
      sections.account,
    ]) {
      expect(names).toContain(kept);
    }
  });

  it("offers delegated private skills to a colleague, and nothing else", () => {
    presentation.localSkillManagement = true;
    renderDialog();
    expect(tabNames().at(-1)).toBe(sections.skills);
    expect(tabNames()).not.toContain(sections.subagents);
  });
});

const colleague = "This page is not available to you. Ask an administrator.";
const pages = {
  subagents: sections.subagents,
  customAgents: sections.customAgents,
  skills: sections.skills,
  // Seats are the administrators' business.
  people: sections.peopleList,
  aiModels: enUS.aiModels.section,
} as const;

describe("the address of a page that isn't offered", () => {
  it.each(Object.entries(pages))("says so to a colleague: %s", (id, title) => {
    renderDialog(id as SettingsSectionId);
    expect(screen.getByRole("status").textContent).toBe(colleague);
    // Named and focused, and no section is marked as the open one.
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: title }),
    );
    expect(document.querySelector("[aria-current=page]")).toBeNull();
    expect(screen.queryByText("Account settings")).toBeNull();
  });

  it.each(["subagents", "customAgents"] as const)(
    "names the provider to an administrator: %s",
    (id) => {
      presentation.administrator = true;
      renderDialog(id);
      expect(screen.getByRole("status").textContent).toBe(
        "This page is not switched on for your company. Ask your provider.",
      );
      cleanup();
      presentation.providerName = "Example Hosting";
      renderDialog(id);
      expect(screen.getByRole("status").textContent).toBe(
        "This page is not switched on for your company. Ask Example Hosting.",
      );
    },
  );

  it("says it in Chinese", () => {
    renderDialog("subagents", zhCN);
    expect(screen.getByRole("status").textContent).toBe(
      "你无法使用此页面。请联系管理员。",
    );
    cleanup();
    presentation.administrator = true;
    renderDialog("subagents", zhCN);
    expect(screen.getByRole("status").textContent).toBe(
      "此页面未对你的公司开启。请联系你的服务提供方。",
    );
    cleanup();
    presentation.providerName = "Example Hosting";
    renderDialog("subagents", zhCN);
    expect(screen.getByRole("status").textContent).toBe(
      "此页面未对你的公司开启。请联系 Example Hosting。",
    );
  });

  it.each(Object.entries(pages))(
    "waits for the server's answer, and reports a missing one: %s",
    (id, title) => {
      presentation.isLoading = true;
      presentation.unread = true;
      renderDialog(id as SettingsSectionId);
      expect(screen.getByRole("status").textContent).toBe("Loading...");
      cleanup();
      renderDialog(id as SettingsSectionId, zhCN);
      expect(screen.getByRole("status").textContent).toBe(zhCN.common.loading);
      cleanup();
      presentation.isLoading = false;
      renderDialog(id as SettingsSectionId);
      expect(screen.getByRole("alert").textContent).toContain(
        enUS.workspace.gatewayUnavailable,
      );
      features.refetch.mockClear();
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(features.refetch).toHaveBeenCalledTimes(1);
      // The button goes with the error, so the title takes the focus.
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: title }),
      );
    },
  );

  it("opens the page once it is offered", async () => {
    presentation.administrator = true;
    presentation.technicalScreens = true;
    renderDialog("subagents");
    expect(await screen.findByText("Subagent settings")).toBeTruthy();
    expect(screen.queryByText(/not switched on/)).toBeNull();
  });
});

describe("the section for people", () => {
  const own = [
    sections.account,
    sections.appearance,
    sections.notification,
    sections.channels,
    sections.memory,
    enUS.connections.section,
    `${companySetupEn.whoTitle}${companySetupEn.whoSecond}`,
    sections.about,
  ];
  const technical = [sections.subagents, sections.customAgents];
  it.each([
    [false, false, "People and seats", []],
    [false, true, "People and seats", technical],
    [true, false, "People", []],
    [true, true, "People", technical],
  ])(
    "changes one name in the whole menu: list %s, technical screens %s",
    (people, technicalScreens, name, last) => {
      Object.assign(presentation, { technicalScreens, features: { people } });
      renderDialog("account");
      const rows = () =>
        [...document.querySelectorAll("nav button")].map(
          (row) => row.textContent,
        );
      expect(rows()).toEqual(own);
      cleanup();
      presentation.administrator = true;
      renderDialog("account");
      expect(rows()).toEqual([
        ...own,
        name,
        enUS.aiModels.section,
        sections.skills,
        ...last,
      ]);
    },
  );

  it("shows neither the list nor the form before the server has said which", () => {
    Object.assign(presentation, {
      administrator: true,
      isLoading: true,
      unread: true,
    });
    renderDialog("people");
    expect(screen.getByRole("status").textContent).toBe("Loading...");
    expect(tabNames()).toContain("People");
    cleanup();
    presentation.isLoading = false;
    renderDialog("people");
    expect(screen.getByRole("alert").textContent).toContain(
      enUS.workspace.gatewayUnavailable,
    );
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText("Only the form")).toBeNull();
    cleanup();
    // An answer from before the last failed read is still an answer.
    presentation.features = { people: true };
    renderDialog("people");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([{}, { people: false }, { people: { page: true } }])(
    "keeps its name and its form while the server offers no list: %j",
    async (features) => {
      presentation.administrator = true;
      presentation.features = features;
      renderDialog("people");
      expect(tabNames()).toContain("People and seats");
      expect(tabNames()).not.toContain("People");
      expect(await screen.findByText("Only the form")).toBeTruthy();
    },
  );

  it("lists the people for an administrator once the server offers it", async () => {
    presentation.administrator = true;
    presentation.features = { people: true };
    renderDialog("people");
    expect(tabNames()).toContain("People");
    expect(tabNames()).not.toContain("People and seats");
    expect(await screen.findByText("List, no page")).toBeTruthy();
  });

  it.each([
    [enUS, colleague],
    [zhCN, "你无法使用此页面。请联系管理员。"],
  ])(
    "says it is not available once the server stops listing: %#",
    async (t, sentence) => {
      presentation.administrator = true;
      presentation.features = { people: true };
      const view = renderDialog("people", t);
      await screen.findByText("List, no page");
      expect(presentation.refreshUser).not.toHaveBeenCalled();

      // The role ended, and this browser does not know it yet.
      presentation.features = {};
      view.rerender(dialog("people", t));
      const said = () => {
        expect(screen.getByRole("status").textContent).toBe(sentence);
        expect(screen.queryByText("Only the form")).toBeNull();
        expect(screen.queryByText(/^List/)).toBeNull();
        expect(tabNames()).not.toContain(t.settings.sections.people);
        expect(tabNames()).not.toContain(t.settings.sections.peopleList);
        expect(document.querySelector("[aria-current=page]")).toBeNull();
        expect(document.activeElement).toBe(
          screen.getByRole("heading", {
            name: t.settings.sections.peopleList,
          }),
        );
      };
      said();
      expect(presentation.refreshUser).toHaveBeenCalled();

      // So it stays when Settings is opened again.
      cleanup();
      renderDialog("people", t);
      said();
    },
  );

  it("asks who this is where it shows the older page", async () => {
    presentation.administrator = true;
    presentation.features = {};
    renderDialog("people");
    await screen.findByText("Only the form");
    expect(presentation.refreshUser).toHaveBeenCalled();
  });

  it("is hidden from an ordinary account, even by link", () => {
    presentation.features = { people: true };
    renderDialog("people");
    expect(tabNames()).not.toContain("People");
    expect(screen.queryByText(/^List/)).toBeNull();
  });
});

it("uses the bot summary only when Telegram is the only known channel", () => {
  channels.telegramKnown = true;
  channels.enabled = true;
  channels.summary = enUS.settings.navigation.telegramNotConnected;
  renderDialog();
  const telegram = screen.getByRole("button", {
    name: enUS.telegramBots.sectionLabel,
  });
  expect(telegram.textContent).toContain(channels.summary);
  expect(telegram.getAttribute("aria-describedby")).toBe(
    "settings-value-channels",
  );
  cleanup();

  for (const state of [
    "mixed",
    "loading",
    "unavailable",
    "orphan",
    "accounts loading",
    "accounts unavailable",
  ]) {
    channels.providers =
      state === "mixed" ? [{ provider: "slack", enabled: true }] : [];
    channels.loading = state === "loading";
    channels.accountsLoading = state === "accounts loading";
    channels.accountsError =
      state === "accounts unavailable" ? new Error("unavailable") : null;
    channels.connections =
      state === "orphan" ? [{ provider: "slack", status: "connected" }] : [];
    channels.error =
      state === "unavailable" ? new Error("catalog unavailable") : null;
    renderDialog();
    if (state === "mixed" || state === "orphan") {
      const generic = screen.getByRole("button", { name: sections.channels });
      expect(generic.textContent).not.toContain(channels.summary);
      expect(generic.hasAttribute("aria-describedby")).toBe(false);
    } else {
      const row = screen.getByRole("button", {
        name: enUS.telegramBots.sectionLabel,
      });
      expect(row.textContent).toContain(channels.summary);
      expect(row.getAttribute("aria-describedby")).toBe(
        "settings-value-channels",
      );
      expect(
        screen.queryByRole("button", { name: sections.channels }),
      ).toBeNull();
    }
    cleanup();
  }
});

it("ignores enabled children of a globally disabled catalog", () => {
  channels.telegramKnown = true;
  channels.providers = [{ provider: "slack", enabled: true }];
  renderDialog();
  expect(tabNames()).toContain(enUS.telegramBots.sectionLabel);
});
