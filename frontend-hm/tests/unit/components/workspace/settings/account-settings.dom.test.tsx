import { afterEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { AccountSettingsPage } from "@/components/workspace/settings/account-settings-page";
import { RuntimeProductProvider } from "@/core/product/context";
import { DEFAULT_IDENTITY } from "@/core/product/identity";

const signOut = rs.fn();
let role: "admin" | "user" = "user";
let company = false;
let displayName = "";
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "example-member",
      name: company ? "Morgan Elliot" : null,
      email: "morgan@example.test",
      system_role: role,
      oauth_provider: company ? "example-company" : null,
    },
    logout: signOut,
  }),
}));
rs.mock("@/core/auth/sign-in-providers", () => ({
  loadSignInProviders: async () => [
    { id: "example-company", display_name: displayName, type: "oidc" },
  ],
}));
rs.mock("@/components/workspace/account-export-dialog", () => ({
  AccountExportDialog: () => (
    <div role="dialog" aria-label="Download all my data" />
  ),
}));

function account() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
        <AccountSettingsPage />
      </RuntimeProductProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  company = false;
  role = "user";
  displayName = "";
  signOut.mockClear();
});

test("a company sign-in shows name, address and the configured sign-in name without role labels", async () => {
  company = true;
  displayName = "Example Sign-in";
  account();
  expect(screen.getByText("Morgan Elliot")).toBeTruthy();
  expect(screen.getByText("morgan@example.test")).toBeTruthy();
  const name = await screen.findByText("(Example Sign-in).");
  expect(name.parentElement!.textContent).toBe(
    "You sign in with your company account (Example Sign-in). Your name and your password are kept there, not in HartMesh.",
  );
  expect(
    screen.queryByText(/\b(Profile|Role|SSO|Oidc|administrator)\b/),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "Change password" })).toBeNull();
});

test("an administrator with an unnamed company sign-in gets the sentence without brackets", async () => {
  company = true;
  role = "admin";
  account();
  expect(
    await screen.findByText(
      "You sign in with your company account. Your name and your password are kept there, not in HartMesh.",
    ),
  ).toBeTruthy();
  expect(
    screen.getByText("You are an administrator at your company."),
  ).toBeTruthy();
});

test("a local account's address, password, export and sign-out controls are available", () => {
  account();
  expect(screen.getByText("morgan@example.test")).toBeTruthy();
  expect(
    screen.getByText("You sign in with this address and a password."),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Change password" })).toBeTruthy();
  expect(screen.getByText("A copy of what you have in HartMesh")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Download all my data/ }));
  expect(
    screen.getByRole("dialog", { name: "Download all my data" }),
  ).toBeTruthy();
  const signOutButton = screen.getByRole("button", { name: "Sign out" });
  expect(signOutButton.className).not.toContain("bg-destructive");
  expect(
    screen.getByText(
      "Signs you out in this browser. Other browsers and devices stay signed in.",
    ),
  ).toBeTruthy();
  fireEvent.click(signOutButton);
  expect(signOut).toHaveBeenCalledOnce();
});

test("one checkbox reveals both password fields and there is no confirmation copy", async () => {
  account();
  fireEvent.click(screen.getByRole("button", { name: "Change password" }));
  const current = await screen.findByLabelText("Current password");
  const next = screen.getByLabelText("New password");
  const show = screen.getByRole("checkbox", { name: "Show the passwords" });
  expect(screen.queryByLabelText(/Confirm/)).toBeNull();
  expect(current.getAttribute("type")).toBe("password");
  expect(next.getAttribute("type")).toBe("password");
  fireEvent.click(show);
  expect(current.getAttribute("type")).toBe("text");
  expect(next.getAttribute("type")).toBe("text");
  fireEvent.click(show);
  expect(current.getAttribute("type")).toBe("password");
  expect(next.getAttribute("type")).toBe("password");
});
