import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const authState = rs.hoisted(() => ({
  user: { id: "owner-a", system_role: "user" },
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => authState }));

import { useAgentsApiEnabled } from "@/core/agents/hooks";
import { fetch } from "@/core/api/fetcher";
import {
  useBranding,
  useCustomerAdministration,
  useBrowserControlEnabled,
  useMcpTasksEnabled,
  useStorage,
  useSubagentBatchesCapability,
  useWorkspacePresentation,
} from "@/core/features/hooks";

const mockedFetch = rs.mocked(fetch);
const clients = new Set<QueryClient>();
const response = {
  agents_api: { enabled: false },
  browser_control: { enabled: true },
  mcp_tasks: { enabled: true },
  subagent_batches: {
    repository_available: true,
    worker_running: false,
    max_running: 3,
  },
  branding: {
    company_name: "  Example Company  ",
    colors: { primary: "#123456", secondary: "invalid" },
    has_logo: true,
    provider: {
      display_name: "Example Hosting",
      support_url: "https://support.example.test/",
    },
  },
  ui: {
    technical_screens: true,
  },
};

function FeatureConsumers() {
  const branding = useBranding();
  const browser = useBrowserControlEnabled();
  const tasks = useMcpTasksEnabled();
  const batches = useSubagentBatchesCapability();
  const presentation = useWorkspacePresentation();
  const agents = useAgentsApiEnabled();
  return (
    <output data-testid="features">
      {JSON.stringify({
        branding,
        browser,
        tasks,
        batches,
        presentation,
        agents,
      })}
    </output>
  );
}

function state() {
  return JSON.parse(screen.getByTestId("features").textContent ?? "{}") as {
    branding: ReturnType<typeof useBranding>;
    browser: ReturnType<typeof useBrowserControlEnabled>;
    tasks: ReturnType<typeof useMcpTasksEnabled>;
    batches: ReturnType<typeof useSubagentBatchesCapability>;
    presentation: ReturnType<typeof useWorkspacePresentation>;
    agents: ReturnType<typeof useAgentsApiEnabled>;
  };
}

function newClient() {
  const client = new QueryClient({
    defaultOptions: { queries: { retryDelay: 0 } },
  });
  clients.add(client);
  return client;
}

function App({ client, show = true }: { client: QueryClient; show?: boolean }) {
  return (
    <QueryClientProvider client={client}>
      {show && <FeatureConsumers />}
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mockedFetch.mockReset();
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  authState.user = { id: "owner-a", system_role: "user" };
  clients.forEach((client) => client.clear());
  clients.clear();
  localStorage.clear();
});

describe("shared feature discovery", () => {
  it("fetches once for concurrent consumers and preserves their selected values", async () => {
    let resolve!: () => void;
    const pending = new Promise<void>((done) => {
      resolve = done;
    });
    mockedFetch.mockImplementation(async () => {
      await pending;
      return Response.json(response);
    });
    render(<App client={newClient()} />);

    expect(state().branding.isLoading).toBe(true);
    expect(state().browser).toEqual({ enabled: false, isLoading: true });
    expect(state().tasks).toEqual({ enabled: false, isLoading: true });
    expect(state().batches.repositoryAvailable).toBe(false);
    expect(state().presentation.technicalScreens).toBe(false);
    expect(mockedFetch).toHaveBeenCalledTimes(1);
    expect(mockedFetch).toHaveBeenCalledWith("/api/features");

    await act(async () => resolve());
    await waitFor(() => expect(state().branding.isLoading).toBe(false));
    expect(state()).toEqual({
      branding: {
        administrator: false,
        providerLabel: null,
        profile: null,
        providerName: null,
        supportURL: null,
        isLoading: false,
      },
      browser: { enabled: true, isLoading: false },
      tasks: { enabled: true, isLoading: false },
      batches: {
        repositoryAvailable: true,
        workerRunning: false,
        maxRunning: 3,
        isLoading: false,
      },
      presentation: {
        technicalScreens: true,
        isLoading: false,
        unread: false,
      },
      agents: { enabled: false, isLoading: false },
    });
    expect(mockedFetch).toHaveBeenCalledTimes(1);
  });

  it("keeps missing optional capabilities and technical screens closed", async () => {
    mockedFetch.mockImplementation(async () =>
      Response.json({ agents_api: { enabled: true } }),
    );
    render(<App client={newClient()} />);
    await waitFor(() => expect(state().branding.isLoading).toBe(false));
    expect(state().branding).toEqual({
      administrator: false,
      providerLabel: null,
      profile: null,
      providerName: null,
      supportURL: null,
      isLoading: false,
    });
    expect(state().browser.enabled).toBe(false);
    expect(state().tasks.enabled).toBe(false);
    expect(state().batches).toEqual({
      repositoryAvailable: false,
      workerRunning: false,
      maxRunning: 0,
      isLoading: false,
    });
    expect(state().presentation).toEqual({
      technicalScreens: false,
      isLoading: false,
      unread: false,
    });
  });

  it("shares bounded retries, keeps failure defaults, and recovers on the next mount", async () => {
    const client = newClient();
    mockedFetch.mockRejectedValue(new Error("Offline"));
    const app = render(<App client={client} />);
    await waitFor(() => expect(state().presentation.isLoading).toBe(false));
    expect(mockedFetch).toHaveBeenCalledTimes(3);
    expect(state().branding.isLoading).toBe(true);
    expect(state().browser).toEqual({ enabled: false, isLoading: false });
    expect(state().tasks).toEqual({ enabled: false, isLoading: false });
    expect(state().batches.repositoryAvailable).toBe(false);
    expect(state().presentation.technicalScreens).toBe(false);
    expect(state().agents).toEqual({ enabled: true, isLoading: false });

    app.rerender(<App client={client} show={false} />);
    mockedFetch.mockImplementation(async () => Response.json(response));
    app.rerender(<App client={client} />);
    await waitFor(() => expect(state().branding.isLoading).toBe(false));
    expect(mockedFetch).toHaveBeenCalledTimes(4);
    expect(state().presentation.technicalScreens).toBe(true);
  });

  it("retains an accepted answer during refetch failure and the agents fallback on a cold mount", async () => {
    const client = newClient();
    mockedFetch.mockImplementation(async () => Response.json(response));
    const app = render(<App client={client} />);
    await waitFor(() => expect(state().branding.isLoading).toBe(false));
    app.rerender(<App client={client} show={false} />);
    mockedFetch.mockRejectedValue(new Error("Offline"));
    app.rerender(<App client={client} />);
    await waitFor(() => expect(mockedFetch).toHaveBeenCalledTimes(4));
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(state().branding.isLoading).toBe(false);
    expect(state().browser.enabled).toBe(true);
    expect(state().presentation.technicalScreens).toBe(true);

    app.unmount();
    mockedFetch.mockClear();
    render(<App client={newClient()} />);
    await waitFor(() => expect(state().presentation.isLoading).toBe(false));
    expect(state().branding.providerName).toBeNull();
    expect(state().branding.isLoading).toBe(true);
    expect(state().agents).toEqual({ enabled: false, isLoading: false });
    expect(state().presentation.technicalScreens).toBe(false);
  });
});

it("does not reuse another account's effective management permissions", async () => {
  let resolveSecond!: (response: Response) => void;
  mockedFetch.mockResolvedValueOnce(
    Response.json({
      agents_api: { enabled: false },
      customer_administration: { local_skill_management: true },
    }),
  );
  mockedFetch.mockImplementationOnce(
    () =>
      new Promise<Response>((resolve) => {
        resolveSecond = resolve;
      }),
  );
  const client = newClient();
  function Management() {
    return (
      <output data-testid="management">
        {String(useCustomerAdministration().localSkillManagement)}
      </output>
    );
  }
  const tree = () => (
    <QueryClientProvider client={client}>
      <Management />
    </QueryClientProvider>
  );
  const view = render(tree());
  await waitFor(() =>
    expect(screen.getByTestId("management").textContent).toBe("true"),
  );
  authState.user = { id: "owner-b", system_role: "admin" };
  view.rerender(tree());
  expect(screen.getByTestId("management").textContent).toBe("false");
  await act(async () =>
    resolveSecond(
      Response.json({
        agents_api: { enabled: false },
        customer_administration: { local_skill_management: false },
      }),
    ),
  );
  expect(screen.getByTestId("management").textContent).toBe("false");
  expect(mockedFetch).toHaveBeenCalledTimes(2);
});

it("closes management controls after a successful discovery is followed by a refetch error", async () => {
  mockedFetch.mockResolvedValueOnce(
    Response.json({
      agents_api: { enabled: false },
      customer_administration: { local_skill_management: true },
    }),
  );
  mockedFetch.mockRejectedValue(new Error("Discovery unavailable"));
  const client = newClient();
  function Management() {
    return (
      <output data-testid="management">
        {String(useCustomerAdministration().localSkillManagement)}
      </output>
    );
  }
  render(
    <QueryClientProvider client={client}>
      <Management />
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(screen.getByTestId("management").textContent).toBe("true"),
  );
  await act(async () => client.invalidateQueries({ queryKey: ["features"] }));
  await waitFor(() =>
    expect(screen.getByTestId("management").textContent).toBe("false"),
  );
});

it("a failure that brings new readers is not asked again by them, but later", async () => {
  mockedFetch.mockRejectedValue(new Error("Offline"));
  let shown = 0;
  function Failure() {
    useBranding();
    useEffect(() => {
      shown += 1;
    }, []);
    return <p>Not available</p>;
  }
  // As a page does that shows one thing while it reads and another afterwards.
  function Page({ late = false }) {
    const { isLoading } = useStorage();
    return (
      <>
        {isLoading ? <p>Reading</p> : <Failure />}
        {late && <Failure />}
      </>
    );
  }
  const client = newClient();
  const page = (late: boolean) => (
    <QueryClientProvider client={client}>
      <Page late={late} />
    </QueryClientProvider>
  );
  const app = render(page(false));
  await screen.findByText("Not available");
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
  expect(shown).toBe(1);
  expect(mockedFetch).toHaveBeenCalledTimes(3);

  const now = Date.now();
  const clock = rs.spyOn(Date, "now").mockReturnValue(now + 31_000);
  mockedFetch.mockImplementation(async () => Response.json(response));
  app.rerender(page(true));
  await waitFor(() => expect(mockedFetch).toHaveBeenCalledTimes(4));
  clock.mockRestore();
});

it("what was given up on stays read while it is asked again", async () => {
  mockedFetch.mockRejectedValue(new Error("Offline"));
  const read: boolean[] = [];
  function Reader() {
    const { isRead, refetch } = useStorage();
    if (read.at(-1) !== isRead) read.push(isRead);
    return <button onClick={() => void refetch()}>Again</button>;
  }
  render(
    <QueryClientProvider client={newClient()}>
      <Reader />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(read).toEqual([false, true]));
  act(() => screen.getByRole("button").click());
  await waitFor(() => expect(mockedFetch).toHaveBeenCalledTimes(6));
  expect(read).toEqual([false, true]);
});
