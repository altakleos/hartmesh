import { expect, it } from "@rstest/core";

import { nameList } from "@/core/i18n/name-list";

it.each([
  [["Slate"], "Slate"],
  [["Slate", "Chatter"], "Slate 和 Chatter"],
  [["Slate", "石板", "Chatter"], "Slate、石板和 Chatter"],
  [["石板", "黏土"], "石板和黏土"],
])("%j in Chinese", (names, text) => {
  expect(nameList(names, "zh-CN")).toBe(text);
});

it("the other word that joins, and English as before", () => {
  expect(nameList(["Slate", "Chatter"], "zh-CN", "disjunction")).toBe(
    "Slate 或 Chatter",
  );
  expect(nameList(["Slate", "Chatter"], "en-US")).toBe("Slate and Chatter");
});
