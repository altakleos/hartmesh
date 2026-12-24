import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

const push = rs.fn();
const leaveSettings = rs.fn((go: () => void) => go());
let settingsOpen = false;

rs.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
rs.mock("@/components/workspace/settings", () => ({
  useSettingsDialog: () => ({ open: settingsOpen, openSettings: rs.fn() }),
}));
rs.mock("@/components/workspace/settings/settings-dialog-store", () => ({
  leaveSettingsThen: (go: () => void) => leaveSettings(go),
}));

import { CommandPalette } from "@/components/workspace/command-palette";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});
afterEach(() => {
  cleanup();
  settingsOpen = false;
  push.mockClear();
  leaveSettings.mockClear();
});

async function type(words: string, locale: "en-US" | "zh-CN" = "en-US") {
  setLocaleInCookie(locale);
  await act(
    async () =>
      void render(
        <I18nProvider initialLocale={locale}>
          <CommandPalette />
        </I18nProvider>,
      ),
  );
  await act(async () => {
    fireEvent.keyDown(document, { key: "k", ctrlKey: true, metaKey: true });
  });
  await act(async () => {
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: words },
    });
  });
  return screen.queryAllByRole("option").map((option) => option.textContent);
}

test.each(["task", "assignment", "Assignments"])(
  "%s leads to the list of tasks and to nothing else",
  async (words) => {
    expect(await type(words)).toEqual(["Scheduled tasks"]);
    fireEvent.click(screen.getByRole("option"));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith("/workspace/scheduled-tasks"),
    );
    expect(leaveSettings).not.toHaveBeenCalled();
  },
);

test("the old word also finds the list in Chinese", async () => {
  expect(await type("assignment", "zh-CN")).toEqual(["定时任务"]);
});

test("from the settings it leaves them first", async () => {
  settingsOpen = true;
  await type("task");
  fireEvent.click(screen.getByRole("option"));
  await waitFor(() =>
    expect(push).toHaveBeenCalledWith("/workspace/scheduled-tasks"),
  );
  expect(leaveSettings).toHaveBeenCalledTimes(1);
});
