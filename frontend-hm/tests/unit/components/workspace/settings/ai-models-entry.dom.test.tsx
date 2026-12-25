import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

/**
 * Verify audience, status text and indicator on the Settings row.
 */
const state = rs.hoisted(() => ({
  role: "admin" as string,
  attention: false,
  switchedOn: 7,
  features: [] as { enabled?: boolean }[],
  summaryReads: 0,
}));

rs.mock("@/core/first-page/company", () => ({
  useCompanyPage: () => ({ offered: false, data: undefined }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u1", system_role: state.role } }),
}));
rs.mock("@/core/ai-models/api", () => ({
  loadSummary: async () => {
    state.summaryReads++;
    return {
      switched_on: state.switchedOn,
      asks_for_administrator: false,
      notices: [],
    };
  },
}));
rs.mock("@/core/features/hooks", () => ({
  useFeatures: (
    select: (features: Record<string, unknown>) => unknown,
    options: { enabled?: boolean },
  ) => {
    state.features.push(options);
    return { data: select({ ai_models_attention: state.attention }) };
  },
  useCustomerAdministration: () => ({ localSkillManagement: false }),
  useTelegram: () => ({ enabled: false, known: false, isLoading: false }),
}));
rs.mock("@/core/telegram-bots/hooks", () => ({
  useTelegramBots: () => ({}),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({ providerName: null }),
  useWorkspacePresentation: () => ({ isLoading: false }),
  useAgentInstances: () => ({ known: false, enabled: false }),
}));
rs.mock("@/core/notification/hooks", () => ({ useNotification: () => ({}) }));
const rowValue = rs.hoisted(() => ({
  hook: (() => undefined) as () => string | undefined,
}));
rs.mock("@/components/workspace/settings/settings-row-values", () => ({
  useSettingsRowValues: () => ({ aiModels: rowValue.hook() }),
}));
rs.mock("@/components/workspace/use-attention", () => ({
  useAttention: () => ({ count: 0, bots: 0 }),
}));
rs.mock("@/components/workspace/settings/use-settings-channels", () => ({
  useSettingsChannels: () => ({ telegramOnly: false, shared: false }),
}));
rs.mock("@/components/workspace/settings/account-settings-page", () => ({
  AccountSettingsPage: () => <p>Account settings</p>,
}));

import { SettingsDialog } from "@/components/workspace/settings/settings-dialog";
import { useAIModelsEntryValue } from "@/core/ai-models/hooks";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

// The real value hook behind the row values the dialog reads.
rowValue.hook = useAIModelsEntryValue;

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient();
  return (
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        {children}
      </I18nContext.Provider>
    </QueryClientProvider>
  );
}

afterEach(() => {
  cleanup();
  state.role = "admin";
  state.attention = false;
  state.switchedOn = 7;
  state.features = [];
  state.summaryReads = 0;
});

describe("the AI models entry", () => {
  it("reports the enabled count", async () => {
    const { result, rerender } = renderHook(() => useAIModelsEntryValue(), {
      wrapper,
    });
    await waitFor(() => expect(result.current).toBe("7 models on"));
    state.switchedOn = 1;
    rerender();
    expect(state.summaryReads).toBe(1);
  });

  it("says one model in the singular", async () => {
    state.switchedOn = 1;
    const { result } = renderHook(() => useAIModelsEntryValue(), { wrapper });
    await waitFor(() => expect(result.current).toBe("1 model on"));
  });

  it("replaces the count with the attention status", async () => {
    state.attention = true;
    const { result } = renderHook(() => useAIModelsEntryValue(), { wrapper });
    await waitFor(() => expect(result.current).toBe("Needs attention"));
  });

  it("reads nothing for someone who is not an administrator", async () => {
    state.role = "user";
    state.attention = true;
    const { result } = renderHook(() => useAIModelsEntryValue(), { wrapper });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(result.current).toBeUndefined();
    expect(state.summaryReads).toBe(0);
    expect(state.features.every((options) => options.enabled === false)).toBe(
      true,
    );
  });

  it("hides this row from ordinary readers", async () => {
    render(<SettingsDialog open />, { wrapper });
    const entry = screen.getByRole("button", { name: "AI models" });
    await waitFor(() =>
      expect(entry.getAttribute("aria-describedby")).toBeTruthy(),
    );
    expect(entry.textContent).toContain("7 models on");
    expect(screen.queryByRole("button", { name: "Provider keys" })).toBeNull();
    cleanup();
    state.role = "user";
    render(<SettingsDialog open />, { wrapper });
    expect(screen.queryByRole("button", { name: "AI models" })).toBeNull();
  });

  it("indicates pending administrator action", async () => {
    state.attention = true;
    render(<SettingsDialog open />, { wrapper });
    const entry = screen.getByRole("button", { name: "AI models" });
    await waitFor(() => expect(entry.textContent).toContain("Needs attention"));
    expect(entry.querySelector("[data-mark='attention']")).not.toBeNull();
  });

  it("does not mark it otherwise", async () => {
    render(<SettingsDialog open />, { wrapper });
    const entry = screen.getByRole("button", { name: "AI models" });
    await waitFor(() => expect(entry.textContent).toContain("7 models on"));
    expect(entry.querySelector("[data-mark='attention']")).toBeNull();
  });
});
