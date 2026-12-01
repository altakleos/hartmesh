import { afterEach, expect, test, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

rs.mock("@/core/agent-instances/api", { spy: true });
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader" } }),
}));

import { ConversationAgentHeader } from "@/components/workspace/chats/conversation-agent-header";
import { request } from "@/core/agent-instances/api";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { I18nProvider } from "@/core/i18n/context";

import { synthDetail } from "../../../fixtures/synth";

const binding = {
  id: "a".repeat(32),
  name: "Researcher",
  status: "active" as const,
  requester_id: "reader",
};
function show(detail: SynthDetail | null, showConnections = false) {
  const client = new QueryClient();
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="en-US">
        <ConversationAgentHeader
          binding={binding}
          detail={detail}
          title={<span>My conversation</span>}
          people={<button type="button">Kim</button>}
          alsoWorking
          showConnections={showConnections}
        />
      </I18nProvider>
    </QueryClientProvider>,
  );
}
afterEach(cleanup);
test("shows the synth, the conversation's title, its people and that other work is going on", () => {
  show(synthDetail({ name: "Researcher" }));
  expect(screen.getByRole("img", { name: "Synth" })).toBeDefined();
  expect(
    screen.getByRole("link", { name: "Researcher" }).getAttribute("href"),
  ).toBe(`/workspace/instances?instance=${binding.id}`);
  expect(screen.getByText("My conversation")).toBeDefined();
  expect(screen.getByRole("button", { name: "Kim" })).toBeDefined();
  expect(screen.getByText("Also working on something else")).toBeDefined();
});
test("never names another conversation, also while the synth's details are unknown", () => {
  show(null);
  expect(screen.getByText("Researcher")).toBeDefined();
  expect(document.body.textContent).not.toContain("another conversation");
});

test("a person it is shared with sees the connections in use and what may be sent", async () => {
  rs.mocked(request)
    .mockReset()
    .mockResolvedValue({
      connections: [{ name: "Weekly notes", host: "notes.example.test" }],
    });
  show(synthDetail({ name: "Researcher", access: "shared" }), true);
  const control = await screen.findByRole("button", {
    name: "When you send a message here, Researcher can use: Weekly notes. What you write or attach can be sent there.",
  });
  fireEvent.click(control);
  const dialog = screen.getByRole("dialog").textContent;
  expect(dialog).toContain(
    "Researcher uses these connections without asking anyone first. Anything in Researcher's library may be sent through them too.",
  );
  expect(dialog).not.toContain("When you send a message here");
  expect(screen.queryByText("notes.example.test")).toBeNull();
  expect(screen.queryByRole("switch")).toBeNull();
});
test("an unavailable feature or paused synth does not read connection details", () => {
  rs.mocked(request).mockReset();
  const off = show(synthDetail({ access: "shared" }), false);
  off.unmount();
  show(synthDetail({ access: "shared", status: "suspended" }), true);
  expect(rs.mocked(request)).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: /can use:/ })).toBeNull();
});
