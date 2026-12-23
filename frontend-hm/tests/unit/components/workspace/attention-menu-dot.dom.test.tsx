import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "toni", permissions: ["agents:read"] } }),
}));

import { SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar";
import { AttentionDot } from "@/components/workspace/attention/nav";
import { I18nContext } from "@/core/i18n/context";
import { enUS, zhCN } from "@/core/i18n/locales";

const server = { open: true, waiting: 3, asked: [] as string[], narrow: true };

function show(zh = false) {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{
          locale: zh ? "zh-CN" : "en-US",
          setLocale: () => undefined,
          t: zh ? zhCN : enUS,
        }}
      >
        <SidebarProvider mark={<AttentionDot />}>
          <SidebarTrigger />
        </SidebarProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
  return client;
}
const button = () => screen.getByRole("button");
const dot = () => button().querySelector("[data-mark='attention']");
/** What the deployment offers was read, and whatever follows from it was asked. */
const settled = async (client: QueryClient) => {
  await waitFor(() =>
    expect(
      client.getQueriesData({ queryKey: ["features"] })[0]?.[1],
    ).toBeTruthy(),
  );
  await act(() => new Promise<void>((done) => setTimeout(done, 50)));
};

beforeEach(() => {
  Object.assign(server, { open: true, waiting: 3, asked: [], narrow: true });
  rs.stubGlobal("matchMedia", () => ({
    matches: server.narrow,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  rs.stubGlobal(
    "fetch",
    rs.fn(async (input: RequestInfo | URL) => {
      const { pathname } = new URL(
        input instanceof Request ? input.url : String(input),
        "http://localhost",
      );
      server.asked.push(pathname);
      return pathname.endsWith("/api/features")
        ? Response.json({
            agents_api: { enabled: true },
            agent_instances: {
              enabled: true,
              execution: "ready",
              reason: null,
              synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
            },
            ...(server.open ? { synth_tasks: true } : {}),
          })
        : Response.json({
            entries: [],
            counts: { pending: server.waiting, answered: 0 },
            next_cursor: null,
          });
    }),
  );
});
afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
});

it.each([
  [false, "Open the menu", "3 waiting for you", "Hide the menu"],
  [true, zhCN.sidebar.openMenu, "3 条等你处理", zhCN.sidebar.hideMenu],
] as const)(
  "marks and names the button of a hidden menu while something waits (Chinese: %s)",
  async (zh, name, told, hide) => {
    show(zh);
    await waitFor(() => expect(dot()).toBeTruthy());
    screen.getByRole("button", { name: `${name} ${told}` });
    // The open menu has the number itself.
    fireEvent.click(button());
    expect(dot()).toBeNull();
    screen.getByRole("button", { name: hide });
  },
);

it("goes once nothing waits", async () => {
  const client = show();
  await waitFor(() => expect(dot()).toBeTruthy());
  server.waiting = 0;
  await act(() => client.invalidateQueries({ queryKey: ["attention"] }));
  await waitFor(() => expect(dot()).toBeNull());
  screen.getByRole("button", { name: "Open the menu" });
});

it("asks nothing and shows nothing while tasks of synths are closed", async () => {
  server.open = false;
  await settled(show());
  expect(dot()).toBeNull();
  expect(server.asked.some((path) => path.includes("attention"))).toBe(false);
});

it("asks nothing where the menu stands beside the page", async () => {
  server.narrow = false;
  show();
  await act(async () => undefined);
  expect(dot()).toBeNull();
  expect(server.asked).toEqual([]);
});
