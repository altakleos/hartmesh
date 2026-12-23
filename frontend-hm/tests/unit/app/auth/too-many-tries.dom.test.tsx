import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createRef, type ReactNode } from "react";

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
}));
rs.mock("next-themes", () => ({
  useTheme: () => ({ theme: "light", resolvedTheme: "light" }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    isAuthenticated: true,
    isLoading: false,
    user: {
      email: "person@example.com",
      needs_setup: true,
      system_role: "user",
    },
  }),
}));
rs.mock("@/components/ui/flickering-grid", () => ({
  FlickeringGrid: () => null,
}));

import SetupPage from "@/app/(auth)/setup/page";
import { ChangePasswordDialog } from "@/components/workspace/settings/change-password-dialog";
import type { Locale } from "@/core/i18n";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

const PASSWORD = "Next-Value-77";
const LOCALES = [
  ["en-US", enUS, "Too many tries. Wait a few minutes, then try again."],
  ["zh-CN", zhCN, "尝试次数过多。 请等几分钟后再试。"],
] as const;

function show(locale: Locale, t: typeof enUS, page: ReactNode) {
  globalThis.fetch = rs.fn(async () =>
    Response.json(
      { detail: { code: "too_many_tries", message: "Raw error" } },
      { status: 429 },
    ),
  ) as typeof fetch;
  render(
    <I18nContext.Provider value={{ locale, setLocale: () => undefined, t }}>
      {page}
    </I18nContext.Provider>,
  );
}

const released = globalThis.fetch;
afterEach(() => {
  cleanup();
  globalThis.fetch = released;
});

for (const [locale, t, sentence] of LOCALES) {
  test(`changing the password says to wait after too many tries (${locale})`, async () => {
    const changed = rs.fn();
    show(
      locale,
      t,
      <ChangePasswordDialog
        opener={createRef()}
        close={() => undefined}
        changed={changed}
      />,
    );
    const copy = t.settings.account;
    for (const label of [copy.currentPassword, copy.newPassword])
      fireEvent.change(screen.getByLabelText(label), {
        target: { value: PASSWORD },
      });
    fireEvent.click(
      screen.getByRole("button", { name: copy.changePasswordTitle }),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(sentence);
    expect(changed).not.toHaveBeenCalled();
  });

  test(`finishing an account says to wait after too many tries (${locale})`, async () => {
    show(locale, t, <SetupPage />);
    for (const label of [
      "One-time password",
      "New password",
      "Confirm new password",
    ])
      fireEvent.change(await screen.findByPlaceholderText(label), {
        target: { value: PASSWORD },
      });
    fireEvent.click(screen.getByRole("button", { name: "Complete Setup" }));
    expect(await screen.findByText(sentence)).toBeTruthy();
  });
}
