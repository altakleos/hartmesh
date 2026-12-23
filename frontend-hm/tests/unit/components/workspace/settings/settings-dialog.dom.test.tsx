import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

/**
 * The wire between `ui.profile` and the settings dialog.
 *
 * The pure filter and the decision hook are tested on their own; nothing else
 * checks that the dialog actually asks. Without this, replacing the call at
 * the top of `SettingsDialog` with a literal `true` leaves the suite green.
 *
 * The end-to-end suite cannot cover it: that harness runs with
 * `DEER_FLOW_AUTH_DISABLED=1`, which injects an administrator server-side, and
 * an administrator is offered every screen under either profile.
 */
const presentation = rs.hoisted(() => ({
  developerSurfacesVisible: true,
  isLoading: false,
  localSkillManagement: false,
  agentsKnown: true,
  user: null as { id: string; system_role: string } | null,
  features: undefined as Record<string, unknown> | undefined,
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
  useDeveloperSurfacesVisible: () => presentation.developerSurfacesVisible,
  useWorkspacePresentation: () => ({ isLoading: presentation.isLoading }),
  useAgentInstances: () => ({
    known: presentation.agentsKnown,
    enabled: true,
  }),
}));

rs.mock("@/components/workspace/settings/account-settings-page", () => ({
  AccountSettingsPage: () => <p>Account settings</p>,
}));

rs.mock("@/components/workspace/settings/add-person-section", () => ({
  AddPersonSection: () => <p>Only the form</p>,
}));
rs.mock("@/components/workspace/settings/people/people-page", () => ({
  PeoplePage: ({ page }: { page?: string }) => <p>List, {page ?? "no page"}</p>,
}));

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: presentation.user }),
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
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

const { sections } = enUS.settings;

function renderDialog(defaultSection?: "skills" | "appearance" | "people") {
  return render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <SettingsDialog open defaultSection={defaultSection} />
    </I18nContext.Provider>,
  );
}

function tabNames() {
  return screen
    .getAllByRole("button")
    .map((button) => button.textContent?.trim())
    .filter(Boolean);
}

afterEach(() => {
  cleanup();
  presentation.developerSurfacesVisible = true;
  presentation.isLoading = false;
  presentation.localSkillManagement = false;
  presentation.user = null;
  presentation.features = undefined;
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
  it("offers Custom agents to everyone, after the main section list, while agents are available", () => {
    presentation.developerSurfacesVisible = false;
    renderDialog();
    const names = tabNames();
    expect(names.indexOf(sections.customAgents)).toBe(
      names.indexOf(sections.about) + 1,
    );
    cleanup();
    presentation.agentsKnown = false;
    renderDialog();
    expect(tabNames()).not.toContain(sections.customAgents);
    presentation.agentsKnown = true;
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

  it("offers every screen where the developer surfaces are visible", () => {
    renderDialog();

    const names = tabNames();
    for (const label of [
      sections.skills,
      enUS.connections.section,
      sections.subagents,
      sections.integrations,
      sections.channels,
      sections.memory,
      sections.account,
    ]) {
      expect(names).toContain(label);
    }
  });

  it("keeps the deployment's screens for administrators only", () => {
    presentation.developerSurfacesVisible = false;

    renderDialog();

    const names = tabNames();
    for (const hidden of [
      sections.skills,
      sections.subagents,
      sections.integrations,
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

  it("offers delegated private skills in business profile without privileged screens", () => {
    presentation.developerSurfacesVisible = false;
    presentation.localSkillManagement = true;
    renderDialog();
    expect(tabNames()).toContain(sections.skills);
    for (const hidden of [sections.subagents, sections.integrations]) {
      expect(tabNames()).not.toContain(hidden);
    }
  });

  it("sends a deep link to a hidden screen somewhere it can go", () => {
    presentation.developerSurfacesVisible = false;

    renderDialog("skills");

    expect(tabNames()).not.toContain(sections.skills);
  });

  it("mounts nothing until the deployment has answered", () => {
    // The screens stay offered while the answer is unknown, so without this a
    // deep link to a hidden one would mount it, and fire its fetches, first.
    presentation.isLoading = true;

    renderDialog("skills");

    expect(screen.getByRole("status")).toBeTruthy();
  });
});

describe("the section for people", () => {
  it.each([undefined, {}, { people: false }, { people: { page: true } }])(
    "keeps its name and its form while the server offers no list: %j",
    async (features) => {
      presentation.user = { id: "a", system_role: "admin" };
      presentation.features = features;
      renderDialog("people");
      expect(tabNames()).toContain("People and seats");
      expect(tabNames()).not.toContain("People");
      expect(await screen.findByText("Only the form")).toBeTruthy();
    },
  );

  it("lists the people for an administrator once the server offers it", async () => {
    presentation.user = { id: "a", system_role: "admin" };
    presentation.features = { people: true };
    renderDialog("people");
    expect(tabNames()).toContain("People");
    expect(tabNames()).not.toContain("People and seats");
    expect(await screen.findByText("List, no page")).toBeTruthy();
  });

  it("is hidden from an ordinary account, even by link", () => {
    presentation.user = { id: "b", system_role: "user" };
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
