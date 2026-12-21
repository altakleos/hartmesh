import { afterEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { ModelNoticeLine } from "@/components/workspace/chats/model-notice-line";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { exportThread } from "@/core/threads/export";

import { read, row } from "../../../../fixtures/ai-models";

const session = rs.hoisted(() => ({
  role: "admin",
  id: "member-a",
  attention: false,
  load: rs.fn(),
  details: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { system_role: session.role, id: session.id } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useFeatures: () => ({ data: session.attention }),
  useBranding: () => ({ providerName: "Elm" }),
}));
rs.mock("@/core/ai-models/api", () => ({
  loadSummary: session.load,
  loadAIModels: session.details,
  loadCompanyKeys: async () => ({
    keys: ["a", "b"].map((id) => ({
      id,
      provider: "relayco",
      last_four: "2357",
    })),
  }),
}));
const issue = (id: string, since: string, asks = true) => ({
  kind: "model_gone",
  id,
  asks,
  since,
  models: [id],
  key: { kind: "provider" },
});
const one = issue("a", "2026-03-02");
const two = issue("b", "2026-03-01");
function show(items = [one, two, issue("c", "2026-02-01", false)]) {
  const client = new QueryClient();
  session.details.mockResolvedValue(
    read([
      row("a", { display_name: "First" }),
      row("b", { display_name: "Second" }),
    ]),
  );
  session.load.mockResolvedValue({ notices: items });
  const tree = () => (
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        <ModelNoticeLine />
      </I18nContext.Provider>
    </QueryClientProvider>
  );
  const view = render(tree());
  return () => view.rerender(tree());
}
afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
  rs.restoreAllMocks();
  session.id = "member-a";
  session.role = "admin";
  session.attention = false;
  session.load.mockReset();
  session.details.mockReset();
  localStorage.clear();
});
it("reads nothing for a member", () => {
  session.role = "user";
  show();
  expect(session.load).not.toHaveBeenCalled();
  expect(session.details).not.toHaveBeenCalled();
});
it("reads again after an overlapping first load and when attention clears", async () => {
  let release!: () => void;
  session.load.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        release = () => resolve({ notices: [] });
      }),
  );
  const refresh = show([one]);
  expect(session.load).toHaveBeenCalledTimes(1);
  session.attention = true;
  refresh();
  release();
  await screen.findByText(/First/);
  expect(session.load).toHaveBeenCalledTimes(2);
  session.load.mockResolvedValue({ notices: [] });
  session.attention = false;
  refresh();
  await waitFor(() => expect(screen.queryByText("Open AI models")).toBeNull());
  refresh();
  expect(session.load).toHaveBeenCalledTimes(3);
});
it.each(["company_key_unreadable", "company_key_moved"])(
  "names the key despite an unlisted model for %s",
  async (kind) => {
    session.load.mockResolvedValueOnce({
      notices: [
        { ...one, models: ["a", "unlisted"] },
        {
          ...two,
          kind,
          models: ["b", "unlisted"],
          key: { kind: "company", id: "b", model_provider: "relayco" },
        },
      ],
    });
    show();
    await screen.findByText("Relayco key ending in 2357");
    expect(screen.getByText("AI models need attention")).toBeTruthy();
    expect(screen.queryByText(/unlisted/)).toBeNull();
  },
);
it("downloads the transcript without the visible controls or alerts", async () => {
  show();
  await screen.findByText(/First/);
  const content = JSON.stringify([
    { type: "ai", content: enUS.chatModels.unanswered },
  ]);
  const download = rs.fn(async () => new Response(content));
  rs.stubGlobal("fetch", download);
  rs.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
    () => undefined,
  );
  const create = rs.spyOn(URL, "createObjectURL").mockReturnValue("blob:chat");
  rs.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  await exportThread("topic", "json");
  expect(await (create.mock.calls[0]![0] as Blob).text()).toBe(content);
  expect(download).toHaveBeenCalledTimes(1);
});
it("keeps the route to settings when label lookup fails", async () => {
  session.details.mockRejectedValueOnce(new Error("not available"));
  show([one]);
  await screen.findByText("Open AI models");
  expect(screen.getByText("AI models need attention")).toBeTruthy();
  expect(screen.queryByText(/from Elm/)).toBeNull();
});
it("keeps dismissals local to this browser user and occurrence", async () => {
  const refresh = show();
  const buttons = await screen.findAllByRole("button", {
    name: /Dismiss.*Elm/,
  });
  expect(buttons).toHaveLength(2);
  expect(buttons[0]?.getAttribute("aria-label")).toContain("Second");
  fireEvent.click(buttons[0]!);
  expect(screen.queryByText(/Second/)).toBeNull();
  refresh();
  expect(session.load).toHaveBeenCalledTimes(1);
  session.id = "member-b";
  refresh();
  await screen.findByText(/Second/);
  cleanup();
  session.id = "member-a";
  show();
  await screen.findByText(/First/);
  expect(screen.queryByText(/Second/)).toBeNull();
  cleanup();
  const change = show();
  await screen.findByText(/First/);
  session.load.mockResolvedValue({ notices: [{ ...two, id: "new-b" }] });
  session.attention = true;
  change();
  await screen.findByText(/Second/);
  session.role = "user";
  change();
  expect(screen.queryByText(/Open AI models/)).toBeNull();
});
it("leaves quiet notifications out and reads no labels until needed", async () => {
  show([issue("a", "2026-02-01", false)]);
  await waitFor(() => expect(session.load).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("Open AI models")).toBeNull();
  expect(session.details).not.toHaveBeenCalled();
});
