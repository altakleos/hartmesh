import { afterEach, expect, test, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { AboutSettingsPage } from "@/components/workspace/settings/about-settings-page";
import { RuntimeProductProvider } from "@/core/product/context";
import { DEFAULT_IDENTITY } from "@/core/product/identity";
import { APP_VERSION } from "@/version";

let role: "admin" | "user" | null = "user";
let provider: string | null = "Example Hosting";
let technicalScreens = false;
let unread = false;
const markdown = "Only the company administrator should read this.";
const copyText = rs.fn(async (_text: string) => true);
rs.mock("@/core/clipboard", () => ({
  writeTextToClipboard: (text: string) => copyText(text),
  installClipboardFallback: () => undefined,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: role ? { id: "example", system_role: role } : null }),
}));
rs.mock("@/core/features", () => ({
  selectAboutMarkdown: rs.fn(),
  useFeatures: () => ({
    data: unread ? undefined : markdown,
    isError: unread,
  }),
  useBranding: () => ({
    providerName: provider,
    supportURL: "https://support.example.test/",
    isLoading: false,
  }),
  useWorkspacePresentation: () => ({ technicalScreens }),
}));
const refetch = rs.fn(async () => undefined);
rs.mock("@/core/features/hooks", () => ({
  useRefreshFeatures: () => () => refetch(),
}));

function about(name = "Example Product") {
  return (
    <RuntimeProductProvider
      snapshot={{ ...DEFAULT_IDENTITY, name }}
      initialLocale="en-US"
    >
      <AboutSettingsPage />
    </RuntimeProductProvider>
  );
}

afterEach(() => {
  cleanup();
  role = "user";
  provider = "Example Hosting";
  copyText.mockClear();
});

test("About shows the product and version to a member without provider attribution", async () => {
  const { container } = render(about());
  expect(screen.getByRole("heading", { name: "Example Product" })).toBeTruthy();
  expect(
    screen.getByText("If something is wrong or missing, ask an administrator."),
  ).toBeTruthy();
  expect(screen.getByText("They may ask you for this.")).toBeTruthy();
  expect(screen.queryByText(/DeerFlow|Example Hosting/)).toBeNull();
  expect(screen.queryByText(markdown)).toBeNull();
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
  expect(container.innerHTML).not.toContain("https://support.example.test/");
  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  await waitFor(() => expect(copyText).toHaveBeenCalledWith(APP_VERSION));
  expect(screen.getByRole("status").textContent).toBe("Copied");
});

test("About says that the technical screens are on, and nothing when they are off", () => {
  role = "admin";
  const { rerender } = render(about());
  expect(screen.queryByText(/technical screens/i)).toBeNull();
  technicalScreens = true;
  rerender(about());
  expect(
    screen.getByText("The technical screens are switched on."),
  ).toBeTruthy();
  technicalScreens = false;
});

test("About can be asked for again when it could not be read", () => {
  unread = true;
  render(about());
  expect(screen.getByRole("alert").textContent).toContain(
    "Gateway is temporarily unavailable.",
  );
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(refetch).toHaveBeenCalledTimes(1);
  unread = false;
});

test("a product name is rendered as plain text", () => {
  render(about("C# Product [Bracket] Co."));
  expect(
    screen.getByRole("heading", {
      name: "C# Product [Bracket] Co.",
    }),
  ).toBeTruthy();
});

test("About carries the resolved version by default", () => {
  render(about());
  expect(screen.getByRole("heading", { name: "Version" })).toBeTruthy();
  expect(screen.getByText(APP_VERSION, { exact: true })).toBeTruthy();
});

test("About waits for the reader role, then offers administrators the provider and version", () => {
  role = null;
  const { rerender } = render(about());
  expect(screen.queryByText(markdown)).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
  role = "admin";
  rerender(about());
  expect(
    screen.getByText("Provided to your company by Example Hosting."),
  ).toBeTruthy();
  const link = screen.getByRole("link", {
    name: "Opens Example Hosting's support page",
  });
  expect(link.textContent).toBe("Service and support");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(screen.getByText(markdown)).toBeTruthy();
  expect(
    screen.getByText("Example Hosting may ask you for this."),
  ).toBeTruthy();
  provider = null;
  rerender(about());
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByText(/Provided to/)).toBeNull();
  expect(
    screen.getByText("Your service provider may ask you for this."),
  ).toBeTruthy();
});
