import {
  afterEach,
  beforeEach,
  describe,
  expect,
  rs,
  test,
} from "@rstest/core";

import type { Model } from "@/core/models/types";

const row = (name: string, extra: Partial<Model> = {}): Model => ({
  id: name,
  name,
  model: name,
  display_name: name,
  ...extra,
});

// Where older bundles kept a model name; read once, never written.
const OLD_GLOBAL = "deerflow.local-settings";
const oldThread = (id: string) => `deerflow.thread-model.${id}`;
// Where picks live now.
const PICK = "deerflow.model-pick";
const pickThread = (id: string) => `deerflow.model-pick.thread.${id}`;
const MARKER = "deerflow.model-pick.adopted";

function storeOldGlobal(name: string) {
  localStorage.setItem(
    OLD_GLOBAL,
    JSON.stringify({ context: { model_name: name, mode: "pro" } }),
  );
}
function oldGlobal(): unknown {
  const raw = localStorage.getItem(OLD_GLOBAL);
  return raw
    ? (JSON.parse(raw) as { context?: { model_name?: unknown } }).context
        ?.model_name
    : undefined;
}

async function load() {
  rs.resetModules();
  const pick = await import("@/core/models/pick");
  const store = await import("@/core/settings/store");
  return { ...pick, ...store };
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  localStorage.clear();
  rs.unstubAllGlobals();
});

describe("picks stored by older versions", () => {
  test("a name equal to the flagged row is not adopted", async () => {
    storeOldGlobal("a");
    localStorage.setItem(oldThread("t1"), "a");
    const { adoptStoredPicks, readPick } = await load();
    adoptStoredPicks([row("a", { default: true }), row("b")]);
    expect(localStorage.getItem(PICK)).toBeNull();
    expect(localStorage.getItem(pickThread("t1"))).toBeNull();
    expect(readPick("t1")).toBeUndefined();
    expect(localStorage.getItem(MARKER)).not.toBeNull();
  });

  test("a non-default pick survives, globally and per conversation", async () => {
    storeOldGlobal("b");
    localStorage.setItem(oldThread("t1"), "gone");
    localStorage.setItem(oldThread("t2"), "a");
    const { adoptStoredPicks, readPick } = await load();
    adoptStoredPicks([row("a", { default: true }), row("b")]);
    expect(localStorage.getItem(PICK)).toBe("b");
    expect(localStorage.getItem(pickThread("t1"))).toBe("gone");
    expect(localStorage.getItem(pickThread("t2"))).toBeNull();
    expect(readPick("t1")).toBe("gone");
    expect(readPick("t2")).toBe("b");
  });

  test("the old keys are left untouched", async () => {
    storeOldGlobal("a");
    localStorage.setItem(oldThread("t1"), "a");
    localStorage.setItem(oldThread("t2"), "b");
    const { adoptStoredPicks, updateLocalSettings } = await load();
    adoptStoredPicks([row("a", { default: true }), row("b")]);
    updateLocalSettings("notification", { enabled: false });
    expect(oldGlobal()).toBe("a");
    expect(localStorage.getItem(oldThread("t1"))).toBe("a");
    expect(localStorage.getItem(oldThread("t2"))).toBe("b");
  });

  test("keeps a name equal to the first row when no row is marked default", async () => {
    storeOldGlobal("a");
    localStorage.setItem(oldThread("t1"), "a");
    const { adoptStoredPicks, readPick } = await load();
    adoptStoredPicks([
      row("a", { default: false }),
      row("b", { default: false }),
    ]);
    expect(localStorage.getItem(PICK)).toBe("a");
    expect(readPick("t1")).toBe("a");
    expect(localStorage.getItem(MARKER)).not.toBeNull();
  });

  test("writes no marker for an empty list", async () => {
    storeOldGlobal("b");
    const { adoptStoredPicks } = await load();
    adoptStoredPicks([]);
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(localStorage.getItem(PICK)).toBeNull();
  });

  test("writes no marker while the list carries no default field", async () => {
    storeOldGlobal("b");
    const { adoptStoredPicks } = await load();
    adoptStoredPicks([row("a"), row("b")]);
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(localStorage.getItem(PICK)).toBeNull();
  });

  test("runs once: later old names are not adopted", async () => {
    const { adoptStoredPicks } = await load();
    adoptStoredPicks([row("a", { default: true }), row("b")]);
    storeOldGlobal("b");
    const again = await load();
    again.adoptStoredPicks([row("a", { default: true }), row("b")]);
    expect(localStorage.getItem(PICK)).toBeNull();
  });

  test("a pick already made in the new keys wins", async () => {
    storeOldGlobal("b");
    localStorage.setItem(oldThread("t1"), "b");
    const { adoptStoredPicks, pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b"), row("c")];
    pickModel("t1", "c", models);
    adoptStoredPicks(models);
    expect(localStorage.getItem(PICK)).toBe("c");
    expect(readPick("t1")).toBe("c");
  });

  test("an old tab writing the old keys does not change the pick", async () => {
    storeOldGlobal("b");
    const { adoptStoredPicks } = await load();
    adoptStoredPicks([row("a", { default: true }), row("b")]);
    storeOldGlobal("a");
    localStorage.setItem(oldThread("t1"), "a");
    const fresh = await load();
    expect(fresh.readPick("t1")).toBe("b");
    expect(fresh.getBaseSettingsSnapshot().context.model_name).toBe("b");
  });

  test("leaves the marker unset when loading errors", async () => {
    storeOldGlobal("b");
    rs.stubGlobal(
      "fetch",
      rs.fn(async () => new Response("down", { status: 503 })),
    );
    const { loadModelsSortingPicks } = await import("@/core/models/hooks");
    await expect(loadModelsSortingPicks()).rejects.toThrow();
    expect(localStorage.getItem(MARKER)).toBeNull();
    expect(localStorage.getItem(PICK)).toBeNull();
  });
});
