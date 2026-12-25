import { describe, expect, test } from "@rstest/core";

import { helloName } from "@/core/first-page/rows";

describe("helloName", () => {
  test("takes the first of several words in Latin letters", () => {
    expect(helloName("Alex Example")).toBe("Alex");
    expect(helloName("  José  Muñoz ")).toBe("José");
  });
  test("keeps every other name whole", () => {
    for (const name of ["Alex", "Example, Alex", "王 小明", "Иван Петров"])
      expect(helloName(name)).toBe(name);
  });
  test("has nobody to name without a name", () => {
    for (const name of [undefined, null, "  "])
      expect(helloName(name)).toBeNull();
  });
});
