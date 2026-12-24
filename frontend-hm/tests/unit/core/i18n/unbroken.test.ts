import { describe, expect, it } from "@rstest/core";

import { plain, wholeDay, wholeName } from "@/core/i18n/unbroken";

describe("what stays on one line", () => {
  it.each([
    ["December 22", "December\u00a022"],
    ["November 12, 2025", "November\u00a012, 2025"],
    ["12月2日", "12\u2060月\u20602\u2060日"],
    ["2025年11月12日", "2025年11\u2060月\u206012\u2060日"],
  ])("a day: %s", (day, held) => {
    expect(wholeDay(day)).toBe(held);
    expect(plain(held)).toBe(day);
  });
  it("a name, unless it can fill a line by itself", () => {
    expect(wholeName("Example ID")).toBe("Example\u00a0ID");
    const long = "The Example Company Single Sign-On";
    expect(wholeName(long)).toBe(long);
  });
});
