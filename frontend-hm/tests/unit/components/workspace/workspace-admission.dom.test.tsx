import { afterEach, expect, rs, test } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  cloneElement,
  useLayoutEffect,
  type ReactElement,
  type ReactNode,
} from "react";

const routing = rs.hoisted(() => ({
  pathname: "/workspace/chats/new",
  searchParams: new URLSearchParams(),
}));
const server = rs.hoisted(() => ({
  result: { tag: "gateway_unavailable" } as unknown,
}));
rs.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined }),
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
  useParams: () => ({}),
  usePathname: () => routing.pathname,
  useSearchParams: () => routing.searchParams,
}));
rs.mock("@/core/static-mode", () => ({ isStaticWebsiteOnly: () => false }));
rs.mock("@/core/config", () => ({
  getBackendBaseURL: () => "",
  getLangGraphBaseURL: () => "http://localhost",
}));
rs.mock("@/core/auth/server", () => ({
  getServerSideUser: async () => server.result,
}));
rs.mock("@/core/i18n/server", () => ({
  detectLocaleServer: async () => "en-US",
}));
rs.mock("@/core/product/server", () => ({
  getServerSideProductIdentity: async () => DEFAULT_IDENTITY,
  productMetadata: async () => ({}),
}));
rs.mock("@/components/ui/sidebar", () => ({
  SidebarInset: ({ children }: { children: ReactNode }) => children,
  SidebarProvider: ({ children }: { children: ReactNode }) => children,
}));
rs.mock("@/components/workspace/command-palette", () => ({
  CommandPalette: () => null,
}));
rs.mock("@/components/workspace/model-load-error-banner", () => ({
  ModelLoadErrorBanner: () => null,
}));
rs.mock("@/components/workspace/settings", () => ({
  SettingsDialogHost: () => null,
}));
rs.mock("@/components/workspace/telegram/setup-host", () => ({
  TelegramSetupHost: () => null,
}));
rs.mock("@/components/workspace/workspace-settings-deep-link", () => ({
  WorkspaceSettingsDeepLink: () => null,
}));
rs.mock("@/components/workspace/workspace-sidebar", () => ({
  WorkspaceSidebar: () => <span>Private workspace chrome</span>,
}));
rs.mock("@/core/extensions/hooks", () => ({
  ExtensionPageBootstrap: () => null,
}));
rs.mock("sonner", () => ({ Toaster: () => null, toast: { dismiss: rs.fn() } }));

import WorkspaceLayout from "@/app/workspace/layout";
import { WorkspaceContent } from "@/app/workspace/workspace-content";
import { AuthProvider, useAuth, type User } from "@/core/auth/AuthProvider";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { RuntimeProductProvider } from "@/core/product/context";
import { DEFAULT_IDENTITY } from "@/core/product/identity";

afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
  routing.pathname = "/workspace/chats/new";
});

function WorkspaceTestProviders({ children }: { children: ReactNode }) {
  return (
    <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
      <AuthProvider initialUser={null}>{children}</AuthProvider>
    </RuntimeProductProvider>
  );
}

function requestURL(input: RequestInfo | URL): string {
  return typeof input === "string"
    ? input
    : input instanceof URL
      ? input.href
      : input.url;
}

async function resolvedLayout(children: ReactNode) {
  // React DOM cannot execute async Server Components. Resolve only the actual
  // WorkspaceContent child as Next would, retaining the layout's client types.
  const outer = (await WorkspaceLayout({ children })) as ReactElement<{
    children: ReactElement<{
      children: ReactElement<Parameters<typeof WorkspaceContent>[0]>;
    }>;
  }>;
  const auth = outer.props.children;
  const workspace = await WorkspaceContent(auth.props.children.props);
  return cloneElement(outer, {}, cloneElement(auth, {}, workspace));
}

test("workspace composition waits for auth recovery and retires account-owned state on switch and logout", async () => {
  const one = {
    id: "one",
    email: "one@example.com",
    system_role: "user" as const,
    needs_setup: false,
  };
  const two = { ...one, id: "two", email: "two@example.com" };
  let lifetime: ReturnType<typeof useFileActionLifetime> | undefined;
  let releaseAuth: (response: Response) => void = () => undefined;
  let releaseLogout: (response: Response) => void = () => undefined;
  const fetch = rs
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (input) => {
      if (requestURL(input).endsWith("/auth/me"))
        return new Promise<Response>((resolve) => {
          releaseAuth = resolve;
        });
      if (requestURL(input).endsWith("/auth/logout"))
        return new Promise<Response>((resolve) => {
          releaseLogout = resolve;
        });
      throw new Error("Unexpected transport");
    });
  function Probe() {
    lifetime = useFileActionLifetime();
    const auth = useAuth();
    return (
      <>
        <p>Account {auth.user?.id}</p>
        <button
          onClick={() => {
            auth.applyUser(two);
          }}
        >
          Switch account
        </button>
        <button onClick={() => void auth.logout()}>Sign out</button>
      </>
    );
  }
  const tree = await WorkspaceContent({
    gatewayUnavailable: true,
    children: <Probe />,
  });
  const app = render(<WorkspaceTestProviders>{tree}</WorkspaceTestProviders>);
  expect(screen.queryByText("Private workspace chrome")).toBeNull();
  await act(async () => releaseAuth(Response.json(one)));
  await screen.findByText("Account one");
  const firstLifetime = lifetime!;
  const firstSignal = firstLifetime.signal;
  firstLifetime.toasts.add("pending-file-notice");
  expect(
    fetch.mock.calls.filter(([url]) => requestURL(url).endsWith("/auth/me")),
  ).toHaveLength(1);
  routing.pathname = "/workspace";
  const index = await WorkspaceContent({
    gatewayUnavailable: true,
    children: <p>Index route control</p>,
  });
  app.rerender(<WorkspaceTestProviders>{index}</WorkspaceTestProviders>);
  await screen.findByText("Index route control");
  expect(screen.getByText("Private workspace chrome")).toBeTruthy();
  expect(firstSignal.aborted).toBe(false);
  expect(firstLifetime.toasts.has("pending-file-notice")).toBe(true);
  routing.pathname = "/workspace/chats/new";
  app.rerender(<WorkspaceTestProviders>{tree}</WorkspaceTestProviders>);
  await screen.findByText("Account one");
  expect(lifetime).toBe(firstLifetime);
  fireEvent.click(screen.getByRole("button", { name: "Switch account" }));
  await screen.findByText("Account two");
  expect(firstSignal.aborted).toBe(true);
  expect(firstLifetime.toasts.size).toBe(0);
  expect(screen.queryByText("Account one")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  await waitFor(() => expect(screen.queryByText("Account two")).toBeNull());
  releaseLogout(Response.json({}));
});

test("unverified workspace entry can run pure route control while private UI stays closed", async () => {
  routing.pathname = "/workspace";
  rs.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({}, { status: 503 }),
  );
  const tree = await WorkspaceContent({
    gatewayUnavailable: true,
    children: <p>Index route control</p>,
  });
  render(<WorkspaceTestProviders>{tree}</WorkspaceTestProviders>);
  await screen.findByText("Index route control");
  expect(screen.queryByText("Private workspace chrome")).toBeNull();
});

test.each(["account", "role", "permissions"])(
  "actual layout retains uncertain SSR context and retires confirmed %s changes",
  async (change) => {
    const one = {
      id: "one",
      email: "one@example.com",
      system_role: "user" as const,
      needs_setup: false,
    };
    const two = { ...one, id: "two", email: "two@example.com" };
    let lifetime: ReturnType<typeof useFileActionLifetime> | undefined;
    rs.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
      Response.json(
        requestURL(input).endsWith("/scheduled-tasks/notices") ? [] : one,
      ),
    );
    const reload = rs
      .spyOn(window.location, "reload")
      .mockImplementation(() => undefined);
    function Probe() {
      lifetime = useFileActionLifetime();
      const { user } = useAuth();
      return <p>Account {user?.id}</p>;
    }
    server.result = { tag: "authenticated", user: one };
    const app = render(await resolvedLayout(<Probe />));
    await screen.findByText("Account one");
    const original = lifetime!;
    const originalSignal = original.signal;
    routing.pathname = "/workspace/chats/another-thread";
    app.rerender(await resolvedLayout(<Probe />));
    expect(lifetime).toBe(original);
    expect(lifetime!.signal).toBe(originalSignal);
    expect(originalSignal.aborted).toBe(false);
    server.result = { tag: "gateway_unavailable" };
    app.rerender(await resolvedLayout(<Probe />));
    await screen.findByText("Account one");
    expect(original.signal.aborted).toBe(false);
    expect(lifetime).toBe(original);
    server.result = { tag: "authenticated", user: { ...one } };
    app.rerender(await resolvedLayout(<Probe />));
    await screen.findByText("Account one");
    const changed =
      change === "account"
        ? two
        : change === "role"
          ? { ...one, system_role: "admin" }
          : { ...one, permissions: ["threads:read"] };
    server.result = { tag: "authenticated", user: changed };
    app.rerender(await resolvedLayout(<Probe />));
    await waitFor(() => expect(screen.queryByText("Account one")).toBeNull());
    expect(original.signal.aborted).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
    for (const result of [
      { tag: "gateway_unavailable" },
      { tag: "authenticated", user: one },
    ]) {
      server.result = result;
      app.rerender(await resolvedLayout(<Probe />));
      expect(screen.queryByText("Account one")).toBeNull();
      expect(screen.queryByText("Private workspace chrome")).toBeNull();
      expect(reload).toHaveBeenCalledTimes(1);
    }
  },
);

test.each(["account", "role", "permissions"])(
  "actual layout permits a verified client %s refresh while SSR props stay unchanged",
  async (change) => {
    const one = {
      id: "one",
      email: "one@example.com",
      system_role: "admin" as const,
      needs_setup: false,
    };
    const next =
      change === "account"
        ? { ...one, id: "two", email: "two@example.com" }
        : change === "role"
          ? { ...one, system_role: "user" as const }
          : { ...one, permissions: ["threads:read"] };
    function access(user: User | null) {
      return (
        user &&
        [user.id, user.system_role, ...(user.permissions ?? [])].join(" ")
      );
    }
    const updatedScope = access(next);
    let lifetime: ReturnType<typeof useFileActionLifetime> | undefined;
    const transition: {
      originalSignal?: AbortSignal;
      originalAbortedAtCommit?: boolean;
    } = {};
    rs.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
      Response.json(
        requestURL(input).endsWith("/scheduled-tasks/notices") ? [] : next,
      ),
    );
    const reload = rs
      .spyOn(window.location, "reload")
      .mockImplementation(() => undefined);
    function Probe() {
      const auth = useAuth();
      lifetime = useFileActionLifetime();
      const currentScope = access(auth.user);
      useLayoutEffect(() => {
        if (currentScope === updatedScope)
          transition.originalAbortedAtCommit =
            transition.originalSignal?.aborted;
      }, [currentScope]);
      return (
        <>
          <p>{currentScope}</p>
          <button onClick={() => void auth.refreshUser()}>
            Refresh account
          </button>
        </>
      );
    }
    server.result = { tag: "authenticated", user: one };
    const app = render(await resolvedLayout(<Probe />));
    await screen.findByText(access(one)!);
    const original = lifetime!;
    transition.originalSignal = original.signal;
    expect(transition.originalSignal.aborted).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Refresh account" }));
    await screen.findByText(access(next)!);
    expect(original.signal.aborted).toBe(true);
    expect(transition.originalAbortedAtCommit).toBe(true);
    expect(reload).not.toHaveBeenCalled();
    // A subsequent consistent SSR result preserves the new account. A newly
    // delivered conflicting result must still retire it before fresh checks.
    server.result = { tag: "authenticated", user: { ...next } };
    app.rerender(await resolvedLayout(<Probe />));
    expect(screen.queryByText(access(next)!)).not.toBeNull();
    expect(reload).not.toHaveBeenCalled();
    server.result = { tag: "authenticated", user: { ...one } };
    app.rerender(await resolvedLayout(<Probe />));
    expect(screen.queryByText(access(next)!)).toBeNull();
    expect(reload).toHaveBeenCalledTimes(1);
  },
);

test("a batched client refresh cannot swallow newly delivered conflicting SSR evidence", async () => {
  const one = {
    id: "one",
    email: "one@example.com",
    system_role: "user" as const,
    needs_setup: false,
  };
  let release: (response: Response) => void = () => undefined;
  let refresh: Promise<void> | undefined;
  rs.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    requestURL(input).endsWith("/auth/me")
      ? new Promise<Response>((resolve) => {
          release = resolve;
        })
      : Promise.reject(new Error("Unexpected request")),
  );
  const reload = rs
    .spyOn(window.location, "reload")
    .mockImplementation(() => undefined);
  function Probe() {
    const auth = useAuth();
    return (
      <>
        <p>Account {auth.user?.id}</p>
        <button
          onClick={() => {
            refresh = auth.refreshUser();
          }}
        >
          Refresh account
        </button>
      </>
    );
  }
  server.result = { tag: "authenticated", user: one };
  const app = render(await resolvedLayout(<Probe />));
  await screen.findByText("Account one");
  fireEvent.click(screen.getByRole("button", { name: "Refresh account" }));
  server.result = { tag: "authenticated", user: { ...one } };
  const freshSSR = await resolvedLayout(<Probe />);
  await act(async () => {
    release(Response.json({ ...one, id: "two" }));
    await refresh;
    app.rerender(freshSSR);
  });
  expect(screen.queryByText("Account two")).toBeNull();
  expect(screen.queryByText("Private workspace chrome")).toBeNull();
  expect(reload).toHaveBeenCalledTimes(1);
});

test("logout retires the layout monitor before delayed verified SSR props arrive", async () => {
  const one = {
    id: "one",
    email: "one@example.com",
    system_role: "user" as const,
    needs_setup: false,
  };
  const reload = rs
    .spyOn(window.location, "reload")
    .mockImplementation(() => undefined);
  let releaseLogout: (response: Response) => void = () => undefined;
  rs.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    requestURL(input).endsWith("/auth/logout")
      ? new Promise<Response>((resolve) => {
          releaseLogout = resolve;
        })
      : Promise.reject(new Error("Unexpected request")),
  );
  function Probe() {
    const auth = useAuth();
    return <button onClick={() => void auth.logout()}>Sign out</button>;
  }
  server.result = { tag: "authenticated", user: one };
  const app = render(await resolvedLayout(<Probe />));
  fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
  await waitFor(() =>
    expect(screen.queryByText("Private workspace chrome")).toBeNull(),
  );
  server.result = { tag: "authenticated", user: { ...one, id: "two" } };
  app.rerender(await resolvedLayout(<Probe />));
  expect(screen.queryByText("Private workspace chrome")).toBeNull();
  expect(reload).not.toHaveBeenCalled();
  releaseLogout(Response.json({}));
});
