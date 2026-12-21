import { describe, expect, it } from "@rstest/core";

import { shownModel } from "@/core/models/pick";
import type { Model } from "@/core/models/types";

const first: Model = {
  id: "first",
  name: "first",
  model: "first",
  display_name: "First",
};
const preferred: Model = {
  id: "preferred",
  name: "preferred",
  model: "preferred",
  display_name: "Preferred",
};
describe("available model selection", () => {
  it("keeps an available selection ahead of an agent default", () => {
    expect(shownModel([first, preferred], "first", "preferred")).toBe(first);
  });
  it("uses an available agent default when the selected provider disappears", () => {
    expect(shownModel([first, preferred], "removed", "preferred")).toBe(
      preferred,
    );
  });
  it("uses the first model when both saved selections disappear", () => {
    expect(shownModel([first], "removed", "preferred")).toBe(first);
  });
  it("does not invent a model for an empty catalog", () => {
    expect(shownModel([], "removed", "preferred")).toBeUndefined();
  });
  it("uses the row the server marks default before the first row", () => {
    expect(
      shownModel([first, { ...preferred, default: true }], "removed"),
    ).toMatchObject({ name: "preferred" });
  });
});
