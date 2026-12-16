import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { act, fireEvent, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  admin: false,
  reason: "operator-hold",
  provider: "North",
  query: "",
  rows: [] as api.InputRequest[],
}));
rs.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.query),
  usePathname: () => "/workspace/attention",
  useRouter: () => ({ replace: rs.fn() }),
}));
rs.mock("@/components/ui/sidebar", () => ({
  SidebarTrigger: () => null,
  SidebarMenuButton: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  SidebarMenuItem: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", permissions: ["agents:read", "agents:write"] },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: "unavailable",
    reason: state.reason,
  }),
  useStorage: () => ({ reason: null }),
  useDocumentTitle: () => undefined,
  useBranding: () => ({
    administrator: state.admin,
    providerName: state.provider || null,
    supportURL: "https://support.example.org",
  }),
}));
rs.mock("@/core/attention/api", () => ({
  ...rs.requireActual<typeof api>("@/core/attention/api"),
  listInput: rs.fn(async (view: string) => ({
    requests: view === "answered" ? [] : state.rows,
    counts: { pending: state.rows.length, answered: 0 },
    has_more: false,
  })),
}));
import AttentionPage from "@/app/workspace/attention/page";
import { AttentionNav } from "@/components/workspace/attention/nav";
import type * as api from "@/core/attention/api";

import { inputRequest } from "../../../fixtures/attention";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

beforeEach(() => {
  state.rows = [inputRequest()];
  state.admin = false;
  state.provider = "North";
  state.reason = "operator-hold";
});
afterEach(cleanSynth);
it.each([
  [false, "North", "Synths are paused."],
  [true, "North", "Synths are paused by North."],
  [true, "", "Synths are paused by your service provider."],
] as const)(
  "keeps the list available during a pause for administrator=%s and provider %s",
  async (admin, provider, label) => {
    state.admin = admin;
    state.provider = provider;
    renderSynth(<AttentionPage />);
    const notice = screen.getByRole("status");
    expect(notice.textContent).toContain(label);
    expect(notice.textContent).toContain(
      "You can still read questions and answer them. Answers are kept until your synths can work again.",
    );
    if (!admin) {
      expect(notice.textContent).not.toContain("North");
      expect(notice.querySelector("a")).toBeNull();
    }
    await screen.findByRole("button", { name: /Which guide/ });
    expect(screen.getAllByRole("heading", { name: "Attention" })).toHaveLength(
      1,
    );
  },
);
it("refreshes both counts without changing the selected view, focus or scroll", async () => {
  const { client } = renderSynth(
    <>
      <AttentionNav enabled />
      <AttentionPage />
    </>,
  );
  const tab = await screen.findByRole("tab", { name: "Waiting for you 1" });
  expect(screen.getByLabelText("1 waiting for your reply")).toBeDefined();
  tab.focus();
  tab.parentElement!.parentElement!.scrollTop = 17;
  state.rows = [];
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  expect(document.activeElement).toBe(tab);
  expect(tab.parentElement!.parentElement!.scrollTop).toBe(17);
  await screen.findByText("Nothing needs your input.");
  expect(tab.textContent).toBe("Waiting for you");
  expect(screen.queryByLabelText("1 waiting for your reply")).toBeNull();
  expect(screen.getByText("Nothing needs your input.")).toBeDefined();
  for (const [name, empty] of [
    ["Answered", "None of your answers is waiting to be read."],
    ["All", "No questions yet."],
  ] as const) {
    fireEvent.click(screen.getByRole("tab", { name }));
    await screen.findByText(empty);
    expect(screen.queryByText(/Every question|Your answers that/)).toBeNull();
  }
  expect(
    screen.queryByText(
      /Mark read|Withdraw request|Request history|Human responses|Request state|Last activity|Refresh/,
    ),
  ).toBeNull();
});
