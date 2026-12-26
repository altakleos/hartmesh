import { afterEach, expect, rs, test } from "@rstest/core";

import {
  DEFAULT_LOCAL_SETTINGS,
  getLocalSettings,
  getThreadModelName,
  LOCAL_SETTINGS_KEY,
  saveLocalSettings,
  saveThreadModelName,
} from "@/core/settings/local";
import {
  getThreadEffortOverride,
  reconcileThreadEffort,
  rememberThreadEffortChoice,
} from "@/core/settings/store";

afterEach(() => {
  rs.unstubAllGlobals();
});

test.each([
  [{}, "per_turn"],
  [{ headerTotal: true, inlineMode: "step_debug" }, "per_turn"],
  [{ headerTotal: true, inlineMode: "per_turn" }, "per_turn"],
  [{ headerTotal: true, inlineMode: "off" }, "off"],
])("reads stored token counts %j as %s", (tokenUsage, inlineMode) => {
  rs.stubGlobal("window", {
    localStorage: { getItem: () => JSON.stringify({ tokenUsage }) },
  });
  expect(getLocalSettings().tokenUsage).toEqual({ inlineMode });
});

test("forgets what the Telegram card stored", () => {
  rs.stubGlobal("window", {
    localStorage: {
      getItem: (key: string) =>
        key === LOCAL_SETTINGS_KEY
          ? JSON.stringify({ telegram: { offerDismissed: true } })
          : null,
    },
  });
  expect(getLocalSettings()).toEqual(DEFAULT_LOCAL_SETTINGS);
});

test("falls back when localStorage access is blocked", () => {
  rs.stubGlobal("window", {
    get localStorage() {
      throw new DOMException("Blocked", "SecurityError");
    },
  });

  expect(getLocalSettings()).toEqual(DEFAULT_LOCAL_SETTINGS);
  expect(getThreadModelName("thread-1")).toBeUndefined();
  expect(() => saveLocalSettings(DEFAULT_LOCAL_SETTINGS)).not.toThrow();
  expect(() => saveThreadModelName("thread-1", "model-1")).not.toThrow();
});

test("remembered effort is per thread and retires when the selected model changes", () => {
  const model = {
    id: "id",
    name: "first",
    model: "a",
    display_name: "First",
    supports_reasoning_effort: true,
  };
  rememberThreadEffortChoice("first-chat", "high");
  rememberThreadEffortChoice("second-chat", "low");
  reconcileThreadEffort("first-chat", "first", model);
  expect(getThreadEffortOverride("first-chat")).toBe("high");
  reconcileThreadEffort("first-chat", "first", {
    ...model,
    name: "replacement",
  });
  expect(getThreadEffortOverride("first-chat")).toBeUndefined();
  expect(getThreadEffortOverride("second-chat")).toBe("low");
  reconcileThreadEffort("second-chat", "first", {
    ...model,
    supports_reasoning_effort: false,
  });
  expect(getThreadEffortOverride("second-chat")).toBeUndefined();
});
