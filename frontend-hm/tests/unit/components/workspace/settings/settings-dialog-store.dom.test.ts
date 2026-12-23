import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";

import {
  backFromChatApp,
  backToSettingsList,
  closeSettingsLayers,
  getSettingsDialogSnapshot,
  leaveSettingsThen,
  openSettingsDialog,
  pushSettingsLayer,
  selectSettingsSection,
  setSettingsDialogOpen,
  subscribeSettingsDialog,
  syncSettingsLocation,
} from "@/components/workspace/settings/settings-dialog-store";

beforeEach(() => {
  rs.spyOn(window, "matchMedia").mockImplementation(
    () => ({ matches: false }) as MediaQueryList,
  );
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
  rs.restoreAllMocks();
});

test("starts closed", () => {
  expect(getSettingsDialogSnapshot()).toMatchObject({
    open: false,
    section: "list",
  });
});

test("opens the named section and writes the address", () => {
  openSettingsDialog("subagents");
  expect(getSettingsDialogSnapshot()).toMatchObject({
    open: true,
    section: "subagents",
  });
  expect(window.location.search).toBe("?settings=subagents");
});

test("closing an address opened directly removes just its Settings parameters", () => {
  window.history.replaceState(
    null,
    "",
    "/?settings=channels&telegram=bot&other=value",
  );
  syncSettingsLocation();
  setSettingsDialogOpen(false);
  expect(getSettingsDialogSnapshot()).toMatchObject({ open: false });
  expect(window.location.search).toBe("?other=value");
});

test("notifies subscribers only when navigation changes", () => {
  const listener = rs.fn();
  const unsubscribe = subscribeSettingsDialog(listener);
  openSettingsDialog("subagents");
  openSettingsDialog("subagents");
  expect(listener).toHaveBeenCalledTimes(1);
  openSettingsDialog("memory");
  expect(listener).toHaveBeenCalledTimes(2);
  unsubscribe();
  openSettingsDialog("about");
  expect(listener).toHaveBeenCalledTimes(2);
});

test.each([
  ["providerKeys", "aiModels"],
  ["tools", "connections"],
  ["integrations", "connections"],
])("an old address of %s opens %s", (address, section) => {
  window.history.replaceState(null, "", `/?settings=${address}`);
  syncSettingsLocation();
  expect(getSettingsDialogSnapshot()).toMatchObject({ open: true, section });
});

test("a wait to leave ends with the page", () => {
  const go = rs.spyOn(window.history, "go").mockImplementation(() => undefined);
  const navigate = rs.fn();
  openSettingsDialog("customAgents");
  leaveSettingsThen(navigate);
  window.dispatchEvent(new Event("pagehide"));
  window.dispatchEvent(new PopStateEvent("popstate"));
  expect(navigate).not.toHaveBeenCalled();

  leaveSettingsThen(navigate);
  window.dispatchEvent(new PopStateEvent("popstate"));
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(go).toHaveBeenCalledTimes(2);
});

test("presses wait while history is on its way", () => {
  const go = rs.spyOn(window.history, "go").mockImplementation(() => undefined);
  openSettingsDialog("appearance");
  setSettingsDialogOpen(false);
  setSettingsDialogOpen(false);
  backFromChatApp();
  backToSettingsList();
  selectSettingsSection("memory");
  expect(go).toHaveBeenCalledTimes(1);
  expect(getSettingsDialogSnapshot().section).toBe("appearance");
  window.dispatchEvent(new PopStateEvent("popstate"));
  selectSettingsSection("memory");
  expect(getSettingsDialogSnapshot().section).toBe("memory");
});

test("closing windows during another move is done after it", () => {
  const go = rs.spyOn(window.history, "go").mockImplementation(() => undefined);
  openSettingsDialog("connections");
  pushSettingsLayer("window");
  const first = rs.fn();
  const second = rs.fn();
  closeSettingsLayers(first);
  closeSettingsLayers(second);
  expect(go).toHaveBeenCalledTimes(1);
  // What the browser does when the move lands.
  window.history.replaceState(
    { workspaceSettings: { depth: 1, fromLink: false, layers: [] } },
    "",
  );
  window.dispatchEvent(new PopStateEvent("popstate"));
  expect(first).toHaveBeenCalledTimes(1);
  expect(second).toHaveBeenCalledTimes(1);
});

test.each([
  ["a press that leaves Settings", () => leaveSettingsThen(() => undefined)],
  ["a first press of the cross", () => setSettingsDialogOpen(false)],
])("after %s, the cross moves nothing more", (_, first) => {
  const go = rs.spyOn(window.history, "go").mockImplementation(() => undefined);
  openSettingsDialog("customAgents");
  first();
  setSettingsDialogOpen(false);
  expect(go).toHaveBeenCalledTimes(1);

  // Once the move has arrived, the next one is made.
  window.dispatchEvent(new PopStateEvent("popstate"));
  setSettingsDialogOpen(false);
  expect(go).toHaveBeenCalledTimes(2);
  window.dispatchEvent(new PopStateEvent("popstate"));
});
