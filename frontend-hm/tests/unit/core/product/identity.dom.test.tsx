import { afterEach, expect, rs, test } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";

const route = rs.hoisted(() => ({ pathname: "/workspace" }));
rs.mock("next/navigation", () => ({ usePathname: () => route.pathname }));
const session = rs.hoisted(() => ({
  connectionStatus: "online",
  user: { id: "account", system_role: "admin" } as {
    id: string;
    system_role: string;
  } | null,
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => session }));
const aboutState = rs.hoisted(() => ({
  answered: true,
  provider: {
    display_name: "Tenant Provider",
    support_url: "https://tenant.example.test",
  } as { display_name: string; support_url: string | null } | null,
  error: false,
  markdown: undefined as string | undefined,
}));
rs.mock("@tanstack/react-query", () => ({
  useQuery: ({
    select,
  }: {
    select: (features: FeaturesResponse) => unknown;
  }) => ({
    data: aboutState.answered
      ? select({
          agents_api: { enabled: false },
          ui: { about_markdown: aboutState.markdown },
          branding: {
            company_name: "Private Tenant",
            has_logo: true,
            provider: aboutState.provider ?? undefined,
          },
        })
      : undefined,
    isError: aboutState.error,
  }),
  useQueryClient: () => ({ getQueryCache: () => ({ find: () => undefined }) }),
}));
rs.mock("@/components/ui/sidebar", () => ({
  useSidebar: () => ({ state: "expanded" }),
  SidebarTrigger: () => null,
  SidebarMenu: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  SidebarMenuItem: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  SidebarMenuButton: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));
rs.mock("@/env", () => ({ env: {} }));

import RootRouteError from "@/app/error";
import { AboutSettingsPage } from "@/components/workspace/settings/about-settings-page";
import { WorkspaceConnectionStatus } from "@/components/workspace/workspace-connection-status";
import { WorkspaceHeader } from "@/components/workspace/workspace-header";
import { WorkspaceSessionGate } from "@/components/workspace/workspace-session-gate";
import type { FeaturesResponse } from "@/core/features";
import { useBranding, useDocumentTitle } from "@/core/features/hooks";
import { useProductName } from "@/core/i18n/context";
import { RuntimeProductProvider, ProductLogo } from "@/core/product/context";
import {
  parseProductIdentity,
  DEFAULT_IDENTITY,
  type ProductIdentity,
} from "@/core/product/identity";
import { ProviderIdentity } from "@/core/product/provider-presentation";
import { APP_VERSION } from "@/version";

function providerAnswer(number: string) {
  aboutState.provider = {
    display_name: `Example Provider ${number}`,
    support_url: `https://support.example.test/${number}`,
  };
}
const png = "data:image/png;base64,iVBORw0KGgo=";
function profile(number: string): ProductIdentity {
  return {
    schema_version: 1,
    mode: "configured",
    name: `Example Product ${number}`,
    product: {
      name: `Example Product ${number}`,
      logo: png,
      browser_icon: png,
    },
    provider: {
      name: `Example Provider ${number}`,
      logo: png,
      support_url: `https://support.example.test/${number}`,
    },
  };
}
function Surface() {
  const name = useProductName();
  const brand = useBranding();
  useDocumentTitle("Chats", name);
  return (
    <>
      <h1>{name}</h1>
      <ProductLogo />
      <ProviderIdentity />
      <span>{brand.providerName}</span>
    </>
  );
}
afterEach(() => {
  cleanup();
  route.pathname = "/workspace";
  session.connectionStatus = "online";
  session.user = { id: "account", system_role: "admin" };
  aboutState.provider = {
    display_name: "Tenant Provider",
    support_url: "https://tenant.example.test",
  };
  document.title = "";
  aboutState.answered = true;
  aboutState.error = false;
  aboutState.markdown = undefined;
});

test("a loading workspace keeps service support hidden after five seconds", () => {
  session.user = null;
  rs.useFakeTimers();
  route.pathname = "/workspace/chats/new";
  try {
    const tree = (gatewayUnavailable: boolean) => (
      <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
        <WorkspaceSessionGate
          route={null}
          gatewayUnavailable={gatewayUnavailable}
        >
          <p>Private workspace</p>
        </WorkspaceSessionGate>
      </RuntimeProductProvider>
    );
    const view = render(tree(false));
    expect(screen.getByText("Loading workspace")).toBeTruthy();
    void act(() => rs.advanceTimersByTime(4999));
    expect(
      screen.queryByRole("link", { name: "Example Provider One support" }),
    ).toBeNull();
    void act(() => rs.advanceTimersByTime(1));
    expect(
      screen.queryByRole("link", { name: "Example Provider One support" }),
    ).toBeNull();
    view.rerender(tree(true));
    view.rerender(tree(false));
    expect(
      screen.queryByRole("link", { name: "Example Provider One support" }),
    ).toBeNull();
    view.unmount();
    expect(rs.getTimerCount()).toBe(0);
  } finally {
    rs.useRealTimers();
  }
});

test("the layout error presents generic recovery without an identity context", () => {
  const retry = rs.fn();
  render(<RootRouteError retry={retry} />);
  expect(
    screen.getByRole("heading", { name: "Page unavailable" }),
  ).toBeTruthy();
  expect(screen.getByText("This page could not load.")).toBeTruthy();
  expect(screen.queryByRole("link", { name: /support/i })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(retry).toHaveBeenCalledTimes(1);
});

test("provider attribution uses the selected locale", async () => {
  providerAnswer("One");
  await act(async () => {
    render(
      <RuntimeProductProvider snapshot={profile("One")} initialLocale="zh-CN">
        <ProviderIdentity />
      </RuntimeProductProvider>,
    );
  });
  const link = screen.getByRole("link", { name: "Example Provider One 支持" });
  expect(link.textContent).toBe("服务与支持：Example Provider One");
});

test("default identity does not supply public provider attribution", () => {
  aboutState.provider = null;
  render(
    <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
      <ProviderIdentity />
    </RuntimeProductProvider>,
  );
  expect(screen.queryByRole("link")).toBeNull();
});

test.each(["One", "Two"])("complete public identity for %s", (number) => {
  providerAnswer(number);
  const data = profile(number);
  expect(parseProductIdentity(data)).toEqual(data);
  render(
    <RuntimeProductProvider snapshot={data} initialLocale="en-US">
      <Surface />
    </RuntimeProductProvider>,
  );
  expect(screen.getByRole("heading").textContent).toBe(data.name);
  expect(document.title).toBe(`Chats - ${data.name}`);
  expect(
    document.querySelector<HTMLLinkElement>('link[rel="icon"]')?.href,
  ).toBe(png);
  expect(
    screen
      .getByRole("link", { name: `${data.provider?.name} support` })
      .getAttribute("href"),
  ).toBe(data.provider?.support_url);
  expect(screen.getByRole("img", { name: `${data.name} logo` })).toBeTruthy();
  expect(screen.queryByText("Tenant Provider")).toBeNull();
});

test("tenant cannot replace configured shell or product information", () => {
  render(
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
      <WorkspaceHeader />
      <AboutSettingsPage />
    </RuntimeProductProvider>,
  );
  expect(screen.queryByText("Private Tenant")).toBeNull();
  expect(
    screen.getByRole("heading", { name: "Example Product One" }),
  ).toBeTruthy();
  expect(screen.getByText(APP_VERSION, { exact: true })).toBeTruthy();
});

test.each([DEFAULT_IDENTITY, profile("One")])(
  "operator Markdown appears above the version for an administrator with $mode identity",
  (identity) => {
    if (identity.mode === "configured") providerAnswer("One");
    aboutState.markdown = [
      "# Example Suite",
      "",
      "Release 2026.11",
      "",
      "| Component | Version |",
      "| --- | --- |",
      "| Document reader | 4.2 |",
      "| Search service | 3.1 |",
      "",
      "[Support portal](https://help.example.test/)",
      "",
      '<iframe src="https://example.test/"></iframe>',
      "",
      "[Unsafe](javascript:alert%281%29)",
    ].join("\n");

    const { container } = render(
      <RuntimeProductProvider snapshot={identity} initialLocale="en-US">
        <AboutSettingsPage />
      </RuntimeProductProvider>,
    );

    expect(screen.getByRole("heading", { name: "Example Suite" })).toBeTruthy();
    expect(screen.getByText("Release 2026.11")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "Document reader" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "4.2" })).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Support portal" }).getAttribute("href"),
    ).toBe("https://help.example.test/");
    expect(screen.queryByRole("img")).toBeNull();
    const provider =
      identity.mode === "configured"
        ? "Example Provider One"
        : "Tenant Provider";
    expect(
      screen.getByRole("link", { name: `Opens ${provider}'s support page` }),
    ).toBeTruthy();
    expect(screen.getByRole("heading", { name: identity.name })).toBeTruthy();
    expect(screen.getByText(APP_VERSION, { exact: true })).toBeTruthy();
    expect(screen.queryByText(/Workspace version|Private Tenant/)).toBeNull();
    expect(container.querySelector("iframe, [href^='javascript:']")).toBeNull();
  },
);

test("the built-in About waits for an answer before displaying default content", () => {
  providerAnswer("One");
  aboutState.answered = false;
  const panel = (
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
      <AboutSettingsPage />
    </RuntimeProductProvider>
  );
  const { rerender } = render(panel);
  expect(screen.getByRole("status").textContent).toBe("Loading...");
  expect(screen.queryByText(APP_VERSION, { exact: true })).toBeNull();

  aboutState.answered = true;
  rerender(
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
      <AboutSettingsPage />
    </RuntimeProductProvider>,
  );
  expect(screen.getByText(APP_VERSION, { exact: true })).toBeTruthy();
  expect(
    screen.getByRole("link", {
      name: "Opens Example Provider One's support page",
    }),
  ).toBeTruthy();
});

test("an unavailable features response does not reveal the default About panel", () => {
  aboutState.answered = false;
  aboutState.error = true;
  render(
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
      <AboutSettingsPage />
    </RuntimeProductProvider>,
  );
  expect(screen.getByRole("alert").textContent).toContain(
    "Gateway is temporarily unavailable.",
  );
  expect(screen.queryByText(APP_VERSION, { exact: true })).toBeNull();
});

test("an explicitly empty About adds no provider Markdown", () => {
  providerAnswer("One");
  aboutState.markdown = "";
  render(
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
      <AboutSettingsPage />
    </RuntimeProductProvider>,
  );
  expect(screen.getByText(APP_VERSION, { exact: true })).toBeTruthy();
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getAllByRole("link")).toHaveLength(1);
  expect(
    screen.getByRole("link", {
      name: "Opens Example Provider One's support page",
    }),
  ).toBeTruthy();
});

test("fresh unavailable page has no invented identity or children", () => {
  render(
    <RuntimeProductProvider snapshot={null} initialLocale="en-US">
      <Surface />
    </RuntimeProductProvider>,
  );
  expect(screen.getByRole("heading").textContent).toBe(
    "Service identity unavailable",
  );
  expect(screen.queryByText("HartMesh")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});

test("the provider keeps the framework's tab icon mounted on refresh", () => {
  const link = document.createElement("link");
  link.rel = "icon";
  link.href = png;
  document.head.append(link);
  try {
    const view = render(
      <RuntimeProductProvider snapshot={profile("Two")} initialLocale="en-US">
        <Surface />
      </RuntimeProductProvider>,
    );
    expect(link.isConnected).toBe(true);
    link.href = "data:,";
    view.rerender(
      <RuntimeProductProvider snapshot={null} initialLocale="en-US">
        <Surface />
      </RuntimeProductProvider>,
    );
    expect(link.href).toBe(png);
    view.unmount();
    expect(link.isConnected).toBe(true);
  } finally {
    link.remove();
  }
});

test("established page retains the complete identity when reader becomes unavailable", () => {
  providerAnswer("Two");
  const { rerender } = render(
    <RuntimeProductProvider snapshot={profile("Two")} initialLocale="en-US">
      <Surface />
    </RuntimeProductProvider>,
  );
  rerender(
    <RuntimeProductProvider snapshot={null} initialLocale="en-US">
      <Surface />
    </RuntimeProductProvider>,
  );
  expect(screen.getByRole("heading").textContent).toBe("Example Product Two");
  expect(screen.getByRole("link").getAttribute("href")).toBe(
    "https://support.example.test/Two",
  );
  expect(document.title).toBe("Chats - Example Product Two");
  expect(screen.getByRole("status")).toBeTruthy();
});

test("unknown, incomplete and mixed identities reject; default remains supported", () => {
  expect(parseProductIdentity(DEFAULT_IDENTITY)).toEqual(DEFAULT_IDENTITY);
  for (const bad of [
    { ...profile("One"), secret: "x" },
    { ...profile("One"), name: "Other" },
    { ...profile("One"), provider: { name: "Incomplete" } },
  ])
    expect(parseProductIdentity(bad)).toBeNull();
});

test("name bounds count Unicode scalar values consistently with the Gateway", () => {
  const body = profile("One");
  body.name = body.product.name = "😀".repeat(40);
  expect(parseProductIdentity(body)).not.toBeNull();
  body.name = body.product.name = "😀".repeat(41);
  expect(parseProductIdentity(body)).toBeNull();
});

// UiConfig predates the strict mounted contract and permits joiners in names.
test("unconfigured mode preserves legacy Unicode names without relaxing configured profiles", () => {
  const legacy = "Example\u200dAssist";
  const body = {
    ...DEFAULT_IDENTITY,
    name: legacy,
    product: { ...DEFAULT_IDENTITY.product, name: legacy },
  };
  expect(parseProductIdentity(body)?.name).toBe(legacy);
  const strict = profile("One");
  strict.name = strict.product.name = legacy;
  expect(parseProductIdentity(strict)).toBeNull();
});

test("the connection notice uses the provider and product's translated identity", () => {
  providerAnswer("One");
  session.connectionStatus = "unreachable";
  render(
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="zh-CN">
      <WorkspaceConnectionStatus />
    </RuntimeProductProvider>,
  );
  const status = screen.getByRole("status");
  expect(status.textContent).toBe(
    "Example Product One 无法连接到服务器。你现在执行的操作可能无法保存或发送。正在重试…",
  );
  expect(status.getAttribute("aria-live")).toBe("polite");
  expect(
    screen
      .getByRole("link", { name: "Example Provider One 支持" })
      .getAttribute("href"),
  ).toBe("https://support.example.test/One");
});

test("connection status has no provider link in a default installation", () => {
  aboutState.provider = null;
  session.connectionStatus = "unreachable";
  const tree = (
    <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
      <WorkspaceConnectionStatus />
    </RuntimeProductProvider>
  );
  const { rerender } = render(tree);
  expect(screen.getByRole("status").textContent).toContain(
    "cannot reach its server",
  );
  expect(screen.queryByRole("link")).toBeNull();
  session.connectionStatus = "reconnected";
  rerender(
    <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
      <WorkspaceConnectionStatus />
    </RuntimeProductProvider>,
  );
  expect(screen.getByRole("status").textContent).toBe("Connected again.");
});

test("configured identity can contain the product alone", () => {
  const body = { ...profile("One"), provider: null };
  expect(parseProductIdentity(body)).toEqual(body);
});

test("only current administrator features supply support, even on a page from an older server", () => {
  const tree = () => (
    <RuntimeProductProvider snapshot={profile("One")} initialLocale="en-US">
      <ProviderIdentity />
    </RuntimeProductProvider>
  );
  aboutState.answered = false;
  aboutState.error = true;
  const { rerender } = render(tree());
  expect(screen.queryByRole("link")).toBeNull();
  aboutState.answered = true;
  aboutState.error = false;
  rerender(tree());
  const link = screen.getByRole("link", { name: "Tenant Provider support" });
  expect(link.querySelector("img")).toBeNull();
  expect(link.getAttribute("href")).toBe("https://tenant.example.test/");
  aboutState.error = true;
  rerender(tree());
  expect(screen.getByRole("link")).toBe(link);
  session.user = { id: "account", system_role: "user" };
  rerender(tree());
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByText(/Tenant Provider|Example Provider/)).toBeNull();
});

test("a support name without a URL is plain text without a logo", () => {
  aboutState.provider = { display_name: "Local Service", support_url: null };
  render(
    <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
      <ProviderIdentity />
    </RuntimeProductProvider>,
  );
  expect(screen.getByText("Service and support: Local Service")).toBeTruthy();
  expect(screen.queryByRole("link")).toBeNull();
  expect(document.querySelector("img")).toBeNull();
});

test.each([
  [png, png, null],
  [null, null, png],
  [png, null, png],
  [null, null, null],
])(
  "installed pictures are independent (%s, %s, %s)",
  (logo, alternate, icon) => {
    const name = "Team\u200dDesk";
    const data = {
      schema_version: 1,
      mode: "pack",
      name,
      product: { name, logo, logo_on_dark: alternate, browser_icon: icon },
      provider: null,
    };
    const snapshot = parseProductIdentity(data);
    expect(snapshot).toEqual(data);
    const view = render(
      <RuntimeProductProvider snapshot={snapshot} initialLocale="en-US">
        <ProductLogo />
        <WorkspaceHeader />
      </RuntimeProductProvider>,
    );
    for (const ground of ["panel", "page"]) {
      const images = view.container.querySelectorAll(
        `img[data-brand="${ground}"]`,
      );
      expect(images.length).toBe(alternate ? 2 : logo ? 1 : 0);
      if (logo)
        expect(images[0]?.getAttribute("data-variant")).toBe(
          alternate ? "normal" : "single",
        );
    }
    expect(
      parseProductIdentity({ ...data, provider: profile("One").provider }),
    ).toBeNull();
    for (const invalid of ["\u0085", "\u2028", "\ud800"]) {
      const bad = "x" + invalid + "y";
      expect(
        parseProductIdentity({
          ...data,
          name: bad,
          product: { ...data.product, name: bad },
        }),
      ).toBeNull();
    }
  },
);
