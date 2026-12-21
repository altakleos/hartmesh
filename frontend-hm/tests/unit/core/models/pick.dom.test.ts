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
  model: `${name}-identifier`,
  display_name: `${name} display`,
  ...extra,
});

const GLOBAL_KEY = "deerflow.model-pick";
const threadKey = (id: string) => `deerflow.model-pick.thread.${id}`;

async function load() {
  rs.resetModules();
  const pick = await import("@/core/models/pick");
  const store = await import("@/core/settings/store");
  return { ...pick, ...store };
}

function storedGlobal(): unknown {
  return localStorage.getItem(GLOBAL_KEY) ?? undefined;
}

beforeEach(() => localStorage.clear());
afterEach(() => localStorage.clear());

describe("row to show", () => {
  test("a listed choice is displayed", async () => {
    const { shownModel } = await load();
    const models = [row("a", { default: true }), row("b")];
    expect(shownModel(models, "b")?.name).toBe("b");
  });

  test("an unlisted choice yields to the agent model", async () => {
    const { shownModel } = await load();
    const models = [row("a", { default: true }), row("b"), row("c")];
    expect(shownModel(models, "gone", "c")?.name).toBe("c");
  });

  test("falls back to the flagged row, then row one", async () => {
    const { shownModel } = await load();
    expect(
      shownModel([row("a"), row("b", { default: true })], undefined)?.name,
    ).toBe("b");
    expect(shownModel([row("a"), row("b")], "gone", "gone")?.name).toBe("a");
    expect(shownModel([], "gone")).toBeUndefined();
  });

  test("marks no default the server did not mark", async () => {
    const { defaultRow } = await load();
    expect(defaultRow([row("a"), row("b")])).toBeUndefined();
    expect(
      defaultRow([row("a", { default: false }), row("b", { default: false })]),
    ).toBeUndefined();
    expect(defaultRow([row("a"), row("b", { default: true })])?.name).toBe("b");
  });

  test("labels a lone row without marks", async () => {
    const { modelOptionLabel } = await load();
    const { enUS } = await import("@/core/i18n/locales/en-US");
    const lone = row("a", { default: true, answering: false });
    expect(modelOptionLabel(lone, [lone], enUS.chatModels)).toBe("a display");
    expect(modelOptionLabel(lone, [lone, row("b")], enUS.chatModels)).toBe(
      "a display · Default · Not answering now",
    );
  });

  test("treats a row without the answering field as answering", async () => {
    const { canAnswer } = await load();
    expect(canAnswer(row("a"))).toBe(true);
    expect(canAnswer(row("a", { answering: true }))).toBe(true);
    expect(canAnswer(row("a", { answering: false }))).toBe(false);
  });
});

describe("stored pick", () => {
  test("a notification change preserves another tab's pick before its storage event", async () => {
    const { readPick, updateLocalSettings } = await load();
    expect(readPick("t1")).toBeUndefined();
    localStorage.setItem(GLOBAL_KEY, "b");
    updateLocalSettings("notification", { enabled: false });
    expect(storedGlobal()).toBe("b");
    window.dispatchEvent(new StorageEvent("storage", { key: GLOBAL_KEY }));
    expect(readPick("t1")).toBe("b");
    const { getLocalSettings } = await import("@/core/settings/local");
    expect(getLocalSettings().notification.enabled).toBe(false);
  });

  test("a mode change does not restore a pick another tab cleared", async () => {
    const { pickModel, readPick, updateThreadSettings } = await load();
    pickModel("t1", "b", [row("a", { default: true }), row("b")]);
    localStorage.removeItem(GLOBAL_KEY);
    updateThreadSettings("t2", "context", { mode: "flash" });
    expect(storedGlobal()).toBeUndefined();
    expect(localStorage.getItem(threadKey("t1"))).toBe("b");
    window.dispatchEvent(new StorageEvent("storage", { key: GLOBAL_KEY }));
    expect(readPick("t1")).toBe("b");
    expect(readPick("t2")).toBeUndefined();
    const { getLocalSettings } = await import("@/core/settings/local");
    expect(getLocalSettings().context.mode).toBe("flash");
  });

  test("an explicit choice or clear still takes effect with a stale cache", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b")];
    expect(readPick("t1")).toBeUndefined();
    localStorage.setItem(GLOBAL_KEY, "b");
    pickModel("t1", "a", models);
    expect(storedGlobal()).toBeUndefined();
    pickModel("t1", "b", models);
    localStorage.removeItem(GLOBAL_KEY);
    pickModel("t2", "b", models);
    expect(storedGlobal()).toBe("b");
    expect(localStorage.getItem(threadKey("t2"))).toBe("b");
  });

  test("an explicit global update leaves a conversation's own pick intact", async () => {
    const { pickModel, readPick, updateLocalSettings } = await load();
    pickModel("t1", "b", [row("a", { default: true }), row("b")]);
    updateLocalSettings("context", { model_name: "c" });
    expect(storedGlobal()).toBe("c");
    expect(readPick("t2")).toBe("c");
    updateLocalSettings("context", { model_name: undefined });
    expect(storedGlobal()).toBeUndefined();
    expect(readPick("t2")).toBeUndefined();
    expect(localStorage.getItem(threadKey("t1"))).toBe("b");
    expect(readPick("t1")).toBe("b");
  });

  test("stores a pick for the conversation and globally", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b")];
    pickModel("t1", "b", models);
    expect(localStorage.getItem(threadKey("t1"))).toBe("b");
    expect(storedGlobal()).toBe("b");
    expect(readPick("t1")).toBe("b");
  });

  test("choosing the flagged row clears any saved choice", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b")];
    pickModel("t1", "b", models);
    pickModel("t1", "a", models);
    expect(localStorage.getItem(threadKey("t1"))).toBeNull();
    expect(storedGlobal()).toBeUndefined();
    expect(readPick("t1")).toBeUndefined();
  });

  test("keeps a pick of the first row when no row is marked default", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: false }), row("b", { default: false })];
    pickModel("t1", "a", models);
    expect(localStorage.getItem(threadKey("t1"))).toBe("a");
    expect(readPick("t1")).toBe("a");
  });

  test("with an agent model, choosing the flagged row stores it", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b"), row("c")];
    pickModel("t1", "c", models, "b");
    pickModel("t1", "a", models, "b");
    expect(localStorage.getItem(threadKey("t1"))).toBe("a");
    expect(readPick("t1")).toBe("a");
  });

  test("with an agent model, choosing that model clears the stored one", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b"), row("c")];
    pickModel("t1", "c", models, "b");
    pickModel("t1", "b", models, "b");
    expect(localStorage.getItem(threadKey("t1"))).toBeNull();
    expect(readPick("t1")).toBeUndefined();
  });

  test("an unlisted agent model leaves the flagged row as the no-choice row", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b")];
    pickModel("t1", "b", models, "gone");
    pickModel("t1", "a", models, "gone");
    expect(readPick("t1")).toBeUndefined();
  });

  test("a conversation's pick wins over the global pick", async () => {
    const { pickModel, readPick } = await load();
    const models = [row("a", { default: true }), row("b"), row("c")];
    pickModel("t1", "b", models);
    pickModel("t2", "c", models);
    expect(readPick("t1")).toBe("b");
    expect(readPick("t2")).toBe("c");
    expect(readPick("t3")).toBe("c");
  });

  test("a write without the model name leaves every stored pick alone", async () => {
    const { pickModel, updateThreadSettings, withoutPick, readPick } =
      await load();
    const models = [row("a", { default: true }), row("b"), row("c")];
    pickModel("t2", "c", models);
    pickModel("t1", "b", models);
    // t2's merged context carries its own pick; a mode change must not copy it.
    updateThreadSettings(
      "t2",
      "context",
      withoutPick({ model_name: "c", mode: "flash" as const }),
    );
    expect(storedGlobal()).toBe("b");
    expect(readPick("t2")).toBe("c");
  });
});

describe("what a run is sent", () => {
  test("sending still works when no row answers", async () => {
    const { shownModel, runModelContext, notAnsweringLine } = await load();
    const { enUS } = await import("@/core/i18n/locales/en-US");
    const models = [
      row("a", { default: true, answering: false }),
      row("b", { answering: false }),
    ];
    const shown = shownModel(models, undefined);
    expect(shown?.name).toBe("a");
    expect(notAnsweringLine(models, shown, enUS.chatModels)).toBeNull();
    expect(shownModel(models, "b")?.name).toBe("b");
    expect(
      runModelContext("b", shownModel(models, "b"), "pro", undefined)
        .model_name,
    ).toBe("b");
  });

  test("an unlisted choice still goes out", async () => {
    const { runModelContext } = await load();
    const shown = row("a", { default: true });
    const sent = JSON.parse(
      JSON.stringify(runModelContext("gone", shown, "pro", undefined)),
    ) as Record<string, unknown>;
    expect(sent.model_name).toBe("gone");
  });

  test("no choice, no model key", async () => {
    const { runModelContext } = await load();
    const shown = row("a", { default: true, supports_thinking: true });
    const context = runModelContext(undefined, shown, "pro", "low");
    expect(Object.keys(context)).not.toContain("model_name");
    expect(context).toMatchObject({ mode: "pro", reasoning_effort: "low" });
  });

  test("follows the row shown for the mode", async () => {
    const { runModelContext } = await load();
    const plain = row("a", { supports_thinking: false });
    expect(runModelContext("a", plain, "ultra", undefined).mode).toBe("flash");
  });
});
