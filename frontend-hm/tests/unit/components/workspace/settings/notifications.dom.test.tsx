import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { NotificationSettingsPage } from "@/components/workspace/settings/notification-settings-page";
import { RuntimeProductProvider } from "@/core/product/context";
import { DEFAULT_IDENTITY } from "@/core/product/identity";

const setPreferences = rs.fn();
const description =
  "This setting is kept in this browser. Other browsers and devices you use have their own.";
rs.mock("@/core/settings", () => ({
  useLocalSettings: () => [
    { notification: { enabled: false } },
    setPreferences,
  ],
}));

function panel(permission: NotificationPermission, isSupported = true) {
  return (
    <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
      <NotificationSettingsPage
        notification={{
          permission,
          isSupported,
          requestPermission: async () => permission,
          showNotification: () => undefined,
        }}
      />
    </RuntimeProductProvider>
  );
}

afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
  setPreferences.mockClear();
});

test.each([
  { permission: "default" as const, supported: true, control: true },
  { permission: "granted" as const, supported: true, control: true },
  { permission: "denied" as const, supported: true, control: false },
  { permission: "default" as const, supported: false, control: false },
])(
  "each browser state explains where the setting is saved (%j)",
  ({ permission, supported, control }) => {
    render(panel(permission, supported));
    const toggle = screen.queryByRole("switch", {
      name: "Tell me when an answer is ready",
    });
    expect(Boolean(toggle)).toBe(control);
    expect(toggle?.hasAttribute("disabled")).not.toBe(true);
    expect(screen.getByText(description)).toBeTruthy();
    if (permission === "denied")
      expect(
        screen.getByText(/This browser is blocking notifications/),
      ).toBeTruthy();
    if (!supported)
      expect(
        screen.getByText(/This browser cannot show notifications/),
      ).toBeTruthy();
  },
);

test("a failed notification resets the stored preference and hides the switch for this page", () => {
  rs.stubGlobal("Notification", function unsupported() {
    throw new Error("Unavailable");
  });
  const view = render(panel("granted"));
  fireEvent.click(screen.getByRole("switch"));
  expect(setPreferences).toHaveBeenLastCalledWith("notification", {
    enabled: false,
  });
  expect(screen.queryByRole("switch")).toBeNull();
  expect(
    screen.getByText(/This browser cannot show notifications/),
  ).toBeTruthy();
  view.unmount();
  render(panel("granted"));
  expect(screen.queryByRole("switch")).toBeNull();
  expect(screen.getByText(description)).toBeTruthy();
});
