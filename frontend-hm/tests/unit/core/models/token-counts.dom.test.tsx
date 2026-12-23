import { afterEach, expect, it, rs } from "@rstest/core";
import { cleanup, renderHook } from "@testing-library/react";

const server = rs.hoisted(() => ({ shown: true, technicalScreens: true }));
rs.mock("@/core/models/hooks", () => ({
  useModels: () => ({ tokenUsageEnabled: server.shown }),
}));
rs.mock("@/core/features/hooks", () => ({
  useWorkspacePresentation: () => ({
    technicalScreens: server.technicalScreens,
  }),
}));

import { useTokenCounts } from "@/core/models/token-counts";
import {
  DEFAULT_LOCAL_SETTINGS,
  LOCAL_SETTINGS_KEY,
} from "@/core/settings/local";
import { updateLocalSettings } from "@/core/settings/store";

const counts = () => renderHook(() => useTokenCounts()).result.current;

afterEach(() => {
  cleanup();
  server.shown = true;
  server.technicalScreens = true;
  updateLocalSettings("tokenUsage", DEFAULT_LOCAL_SETTINGS.tokenUsage);
});

it("ends the counts with the technical screens, whatever the models said before", () => {
  // The list of models is read once; an earlier Gateway counted for everybody.
  server.technicalScreens = false;
  expect(counts()).toBe("off");
});

it("shows the counts only where the server does", () => {
  expect(counts()).toBe("per_turn");
  server.shown = false;
  expect(counts()).toBe("off");
});

it("keeps a choice that was stored in this browser", () => {
  updateLocalSettings("tokenUsage", { headerTotal: true, inlineMode: "off" });
  expect(localStorage.getItem(LOCAL_SETTINGS_KEY)).toContain('"off"');
  expect(counts()).toBe("off");
});
