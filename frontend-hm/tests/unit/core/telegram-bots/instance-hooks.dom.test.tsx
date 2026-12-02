import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, screen, waitFor } from "@testing-library/react";

const state = rs.hoisted(() => ({
  user: { id: "alice", system_role: "user", permissions: ["agents:read"] },
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: state.user }),
}));
rs.mock("@/core/features/hooks", () => ({
  useTelegram: () => ({ known: true }),
  useAgentInstances: () => ({ known: true, enabled: true }),
}));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
import { useTelegramInstanceDiscovery } from "@/core/telegram-bots/instance-hooks";

import {
  clearClients,
  json,
  queries,
  renderWithClient,
} from "../../components/workspace/telegram/support";
function Discovery() {
  const read = useTelegramInstanceDiscovery();
  return (
    <output>
      {read.complete
        ? read.instances.map((entry) => entry.name).join(",")
        : read.error
          ? "failed"
          : "waiting"}
    </output>
  );
}
beforeEach(() => {
  state.user = {
    id: "alice",
    system_role: "user",
    permissions: ["agents:read"],
  };
});
afterEach(() => {
  cleanup();
  clearClients();
  rs.unstubAllGlobals();
});
it("publishes the complete paginated list through the authenticated API client", async () => {
  rs.stubGlobal(
    "fetch",
    rs.fn(async (url: string) => {
      const p = new URL(url, "http://app.test").searchParams;
      const instances =
        p.get("offset") === "0"
          ? Array.from({ length: 100 }, (_, i) => ({
              id: String(i),
              name: `Synth${i}`,
            }))
          : [{ id: "last", name: "Last synth" }];
      return json({ instances });
    }),
  );
  renderWithClient(<Discovery />);
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toContain(
      "Synth99,Last synth",
    ),
  );
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(
    rs
      .mocked(fetch)
      .mock.calls.every(([, init]) => init?.credentials === "include"),
  ).toBe(true);
});
it("does not publish a partial list and retires the reader on account change", async () => {
  const held: { signal: AbortSignal; resolve: (response: Response) => void }[] =
    [];
  rs.stubGlobal(
    "fetch",
    rs.fn(
      async (_url: string, init?: RequestInit) =>
        new Promise<Response>((resolve) => {
          held.push({ signal: init!.signal!, resolve });
        }),
    ),
  );
  const tree = renderWithClient(<Discovery />);
  await waitFor(() => expect(held).toHaveLength(1));
  await act(async () =>
    held[0]!.resolve(
      json({
        instances: Array.from({ length: 100 }, (_, i) => ({
          id: String(i),
          name: "Private synth",
        })),
      }),
    ),
  );
  await waitFor(() => expect(held).toHaveLength(2));
  expect(screen.queryByText(/Private synth/)).toBeNull();
  state.user = { ...state.user, id: "bob" };
  tree.rerender(
    <QueryClientProvider client={queries()}>
      <Discovery />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(held).toHaveLength(3));
  expect(held[1]!.signal.aborted).toBe(true);
  await act(async () => {
    held[1]!.resolve(json({ instances: [{ id: "late", name: "Old synth" }] }));
    held[2]!.resolve(json({ instances: [] }));
  });
  expect(screen.queryByText(/Private synth|Old synth/)).toBeNull();
});
it("fails closed without the read ceiling and makes no discovery request", async () => {
  state.user.permissions = [];
  rs.stubGlobal("fetch", rs.fn());
  renderWithClient(<Discovery />);
  await act(async () => undefined);
  expect(fetch).not.toHaveBeenCalled();
});
